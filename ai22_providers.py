"""Stateless transports. No redirects, environmental proxies, or credential-bearing URLs."""
import http.client
import json
import re
import socket
import time
from urllib.parse import quote, urlsplit

from connection_manager import validate_target_address, validate_url


# Protocol, API root, intended network. Compatible servers may be given custom roots.
PRESETS = {
    'Ollama': ('ollama', 'http://ollama:11434', True),
    'OpenAI': ('openai', 'https://api.openai.com/v1', False),
    'Azure OpenAI': ('openai', 'https://RESOURCE.openai.azure.com/openai/v1', False),
    'Anthropic Claude': ('anthropic', 'https://api.anthropic.com/v1', False),
    'Google Gemini': ('gemini', 'https://generativelanguage.googleapis.com/v1beta', False),
    'Vertex AI': ('vertex', 'https://REGION-aiplatform.googleapis.com/v1/projects/PROJECT/locations/REGION/publishers/google', False),
    'AWS Bedrock': ('bedrock', 'https://bedrock-runtime.REGION.amazonaws.com', False),
    'OpenRouter': ('compatible', 'https://openrouter.ai/api/v1', False),
    'Mistral': ('compatible', 'https://api.mistral.ai/v1', False),
    'DeepSeek': ('compatible', 'https://api.deepseek.com/v1', False),
    'Groq': ('compatible', 'https://api.groq.com/openai/v1', False),
    'xAI': ('compatible', 'https://api.x.ai/v1', False),
    'Together': ('compatible', 'https://api.together.xyz/v1', False),
    'Fireworks': ('compatible', 'https://api.fireworks.ai/inference/v1', False),
    'Perplexity': ('compatible', 'https://api.perplexity.ai', False),
    'LM Studio': ('compatible', 'http://lmstudio:1234/v1', True),
    'vLLM': ('compatible', 'http://vllm:8000/v1', True),
    'LocalAI': ('compatible', 'http://localai:8080/v1', True),
    'Eigener Endpunkt': ('compatible', '', False),
}
MAX_RESPONSE = 2 * 1024 * 1024
MODEL = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9_:@./+-]{0,255}')


class AIError(ValueError):
    """Only static error codes can cross a transport boundary."""


def model_id(value):
    if not isinstance(value, str) or not MODEL.fullmatch(value) or '..' in value:
        raise AIError('model_id')
    return value


def validate_root(url, local):
    try:
        if not re.fullmatch(r'https?://[A-Za-z0-9.:\[\]/_-]{1,512}', url) or '..' in url:
            raise AIError('url')
        validate_url(url)
    except Exception:
        raise AIError('url') from None
    if not local and not url.startswith('https://'):
        raise AIError('https')
    return url.rstrip('/')


def _request(profile, key, path, body, deadline, *, stream=False, catalog=False):
    import ipaddress
    url = validate_root(profile['url'], profile['local'])
    proto = profile['protocol']
    if catalog and proto == 'vertex':
        # Vertex invocation includes the project and location; Model Garden listing does not.
        url = re.sub(r'/v1/projects/[^/]+/locations/[^/]+/publishers/google$', '/v1/publishers/google', url)
    if catalog and proto == 'bedrock':
        # Only map official regional runtime hosts to their corresponding control plane.
        url = re.sub(r'^https://bedrock-runtime\.([a-z0-9-]+)\.amazonaws\.com$',
                     r'https://bedrock.\1.amazonaws.com', url)
    target = urlsplit(url)
    port = target.port or (443 if target.scheme == 'https' else 80)
    headers = {'Accept': 'text/event-stream' if stream and proto != 'ollama' else 'application/json',
               'Content-Type': 'application/json', 'Connection': 'close'}
    if proto == 'anthropic':
        headers['anthropic-version'] = '2023-06-01'
    if key:
        if proto in ('anthropic', 'gemini', 'cleanuparr'):
            headers['x-goog-api-key' if proto == 'gemini' else 'x-api-key'] = key
        else:
            headers['Authorization'] = 'Bearer ' + key
    conn = None
    try:
        rows = socket.getaddrinfo(target.hostname, port, type=socket.SOCK_STREAM)
        ip = validate_target_address(rows[0][4][0])
        addr = ipaddress.ip_address(ip)
        local = (addr.is_private or addr.is_loopback or
                 addr.version == 4 and addr in ipaddress.ip_network('100.64.0.0/10'))
        if bool(local) != profile['local']:
            raise AIError('network_scope')
        cls = http.client.HTTPSConnection if target.scheme == 'https' else http.client.HTTPConnection
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise AIError('timeout')
        conn = cls(target.hostname, port, timeout=remaining)
        # Pin the validated address but retain the host for TLS, SNI and Host.
        conn._create_connection = lambda _a, timeout, *_: socket.create_connection((ip, port), timeout)
        conn.request('POST' if body is not None else 'GET', target.path + path,
                     None if body is None else json.dumps(body, ensure_ascii=False).encode(), headers)
        sock = conn.sock
        with conn.getresponse() as response:
            if response.status != 200:
                raise AIError('http_' + str(response.status))
            data = bytearray()
            if stream:
                from rationale25 import Live
                progress = Live(proto, key)
            while True:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise AIError('timeout')
                if sock is not None and sock.fileno() >= 0:
                    sock.settimeout(left)
                chunk = response.read1(65536)
                if not chunk:
                    break
                data.extend(chunk)
                if len(data) > MAX_RESPONSE:
                    raise AIError('size')
                if stream:
                    progress.update(data)
        return _stream(data, proto) if stream else json.loads(data)
    except AIError:
        raise
    except TimeoutError:
        raise AIError('timeout') from None
    except Exception:
        raise AIError('transport') from None
    finally:
        if conn:
            conn.close()


def _stream(data, proto):
    parts, last, done = [], {}, False
    for line in data.decode().splitlines():
        if not line or line.startswith(':'):
            continue
        if proto == 'ollama':
            last = json.loads(line)
            parts.append(last.get('message', {}).get('content', ''))
            done = last.get('done') is True
        elif line.startswith('data:'):
            line = line[5:].strip()
            if line == '[DONE]':
                done = True
                break
            event = json.loads(line)
            if 'error' in event:
                raise AIError('stream')
            if event.get('choices'):
                parts.append(event['choices'][0]['delta'].get('content') or '')
            if event.get('usage'):
                last['usage'] = event['usage']
    if not done:
        raise AIError('stream')
    if proto == 'ollama':
        last['message'] = {'content': ''.join(parts)}
    else:
        last['choices'] = [{'message': {'content': ''.join(parts)}}]
    return last


def models(profile, key):
    proto = profile['protocol']
    path, items, field = {
        'ollama': ('/api/tags', 'models', 'name'),
        'bedrock': ('/foundation-models', 'modelSummaries', 'modelId'),
        'gemini': ('/models?pageSize=1000', 'models', 'name'),
        'vertex': ('/models', 'publisherModels', 'name'),
    }.get(proto, ('/models', 'data', 'id'))
    deadline = time.monotonic() + profile['timeout']
    result = set()
    for _ in range(6):
        page = _request(profile, key, path, None, deadline, catalog=True)
        if not isinstance(page, dict) or not isinstance(page.get(items), list):
            raise AIError('catalog')
        for row in page[items]:
            name = row.get(field) if isinstance(row, dict) else None
            if proto in ('gemini', 'vertex') and isinstance(name, str):
                name = name.split('models/')[-1]
            if isinstance(name, str) and MODEL.fullmatch(name) and '..' not in name and not (key and key in name):
                result.add(name)
        if proto in ('gemini', 'vertex') and page.get('nextPageToken'):
            path = '/models?pageToken=' + quote(str(page['nextPageToken']), safe='')
        elif proto == 'anthropic' and page.get('has_more') and page.get('last_id'):
            path = '/models?after_id=' + quote(page['last_id'], safe='')
        else:
            break
    return sorted(result)[:2000]


def keep_alive(profile):
    minutes=profile.get('keep_alive_minutes',2)
    return f'{minutes}m' if minutes else 0


def _check_ollama(p,key,model,deadline):
    if p['local']:
        # A local API may relay prompts to Ollama Cloud.
        if re.search(r'[-:]cloud(?:[-:]|$)', model.lower()):
            raise AIError('cloud')
        detail = _request(p, key, '/api/show', {'model': model}, deadline)
        if not isinstance(detail, dict) or detail.get('remote_model') or detail.get('remote_host') or not detail.get('model_info'):
            raise AIError('cloud')


class Completion(tuple):
    """Preserve the three field interface for existing provider clients."""
    def __new__(cls, values, cost=None):
        value = super().__new__(cls, values)
        value.cost = cost
        return value


def complete(p, key, model, system, prompt, options, deadline):
    model_id(model)
    proto = p['protocol']
    tokens, temp, stream = options['tokens'], options['temperature'], options['stream']
    if stream and proto not in ('ollama', 'openai', 'compatible'):
        raise AIError('stream')
    turns = [{'role': 'system', 'content': system}, {'role': 'user', 'content': prompt}]
    if proto == 'ollama':
        _check_ollama(p,key,model,deadline)
        body = {'model': model, 'messages': turns, 'format': 'json', 'stream': stream,
                'keep_alive': keep_alive(p), 'options': {'temperature': temp, 'num_predict': tokens,
                                                'num_ctx': p['context']}}
        if model.lower().startswith(('qwen3', 'deepseek-r1')):
            body['think'] = False
        path = '/api/chat'
    elif proto == 'anthropic':
        path, body = '/messages', {'model': model, 'system': system, 'messages': turns[1:],
                                   'max_tokens': tokens, 'temperature': temp}
    elif proto in ('gemini', 'vertex'):
        path = '/models/' + quote(model, safe='') + ':generateContent'
        body = {'systemInstruction': {'parts': [{'text': system}]},
                'contents': [{'role': 'user', 'parts': [{'text': prompt}]}],
                'generationConfig': {'temperature': temp, 'maxOutputTokens': tokens,
                                     'responseMimeType': 'application/json'}}
    elif proto == 'bedrock':
        path = '/model/' + quote(model, safe='') + '/converse'
        body = {'system': [{'text': system}], 'messages': [{'role': 'user', 'content': [{'text': prompt}]}],
                'inferenceConfig': {'maxTokens': tokens, 'temperature': temp}}
    else:
        path, body = '/chat/completions', {'model': model, 'messages': turns, 'stream': stream,
                                           'response_format': {'type': 'json_object'}}
        body['max_completion_tokens' if proto == 'openai' else 'max_tokens'] = tokens
        # GPT-6 accepts only the provider default, including during JSON probes.
        if not model.lower().startswith(('gpt-5', 'gpt-6', 'o1', 'o3', 'o4')):
            body['temperature'] = temp
        if stream and proto == 'openai':
            body['stream_options'] = {'include_usage': True}
    data = _request(p, key, path, body, deadline, stream=stream)
    try:
        usage = data.get('usage') or {}
        if proto == 'ollama':
            result = data['message']['content'], data.get('prompt_eval_count'), data.get('eval_count')
        elif proto == 'anthropic':
            result = data['content'][0]['text'], usage.get('input_tokens'), usage.get('output_tokens')
        elif proto in ('gemini', 'vertex'):
            usage = data.get('usageMetadata') or {}
            result = (data['candidates'][0]['content']['parts'][0]['text'], usage.get('promptTokenCount'),
                      (usage.get('candidatesTokenCount') or 0) + (usage.get('thoughtsTokenCount') or 0))
        elif proto == 'bedrock':
            result = data['output']['message']['content'][0]['text'], usage.get('inputTokens'), usage.get('outputTokens')
        else:
            result = data['choices'][0]['message']['content'], usage.get('prompt_tokens'), usage.get('completion_tokens')
        if not isinstance(result[0], str) or key and key in result[0]:
            raise AIError('malformed')
        return Completion(result, usage.get('cost'))
    except Exception:
        raise AIError('malformed') from None


def capability(p, key, model, name, deadline):
    """Test a single optional feature with synthetic data, never invoke a returned tool."""
    import math
    model_id(model)
    protocol = p['protocol']
    if protocol == 'ollama':
        _check_ollama(p, key, model, deadline)
    openai = protocol in ('openai', 'compatible')
    gemini = protocol in ('gemini', 'vertex')
    if name == 'embedding':
        if openai or protocol == 'ollama':
            url = '/embeddings' if openai else '/api/embed'
            probe={'model':model, 'input':'Test'}
            if not openai: probe['keep_alive']=keep_alive(p)
            raw = _request(p, key, url, probe, deadline)
            values = raw['data'][0]['embedding'] if openai else raw['embeddings'][0]
        elif protocol == 'gemini':
            raw = _request(p,key,'/models/'+quote(model,safe='')+':embedContent',
                           {'content':{'parts':[{'text':'Test'}]}},deadline)
            values = raw['embedding']['values']
        else:
            raise AIError('capability')
        if not isinstance(values,list) or len(values)<2 or not all(type(v) in (float,int) and math.isfinite(v) for v in values):
            raise AIError('capability')
        return
    if name not in ('tools','image'):
        raise AIError('capability')
    vision = name == 'image'
    prompt = ('Return only the dominant color of the image in English.' if vision else
              'Call books_probe with no arguments. Do not write any text.')
    # Fixed 32x32 blue test tile; a test never reads the library or submits user pictures.
    image = 'iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAIAAAD8GO2jAAAAJklEQVR4nO3NsQkAAAjAsP7/tF7hIASyp5pjAoFAIBAIBAKB4EmwOkv8Lm7+zY4AAAAASUVORK5CYII='
    schema = {'type':'object','properties':{}}
    tool = {'name':'books_probe','description':'Probe','parameters':schema}
    if gemini:
        user = {'parts':[{'text':prompt}]}
        body = {'contents':[user],'generationConfig':{'maxOutputTokens':128}}
        if vision:
            user['parts'].append({'inlineData':{'mimeType':'image/png','data':image}})
        else:
            body['tools']=[{'functionDeclarations':[tool]}]
        data = _request(p,key,'/models/'+quote(model,safe='')+':generateContent',body,deadline)
        part = data['candidates'][0]['content']['parts'][0]
        answer = part['text'] if vision else part['functionCall']['name']
    elif protocol == 'anthropic':
        content = [{'type':'text','text':prompt}]
        body = {'model':model,'max_tokens':128,'messages':[{'role':'user','content':content}]}
        if vision:
            content.append({'type':'image','source':{'type':'base64','media_type':'image/png','data':image}})
        else:
            body['tools']=[{'name':'books_probe','description':'Probe','input_schema':schema}]
        data = _request(p,key,'/messages',body,deadline)
        answer = data['content'][0]['text'] if vision else next(x['name'] for x in data['content'] if x['type']=='tool_use')
    elif protocol == 'bedrock':
        content = [{'text':prompt}]
        body = {'messages':[{'role':'user','content':content}], 'inferenceConfig':{'maxTokens':128}}
        if vision:
            content.append({'image':{'format':'png','source':{'bytes':image}}})
        else:
            body['toolConfig']={'tools':[{'toolSpec':{'name':'books_probe','description':'Probe','inputSchema':{'json':schema}}}]}
        data = _request(p,key,'/model/'+quote(model,safe='')+'/converse',body,deadline)
        result = data['output']['message']['content'][0]
        answer = result['text'] if vision else result['toolUse']['name']
    elif openai or protocol == 'ollama':
        message = {'role':'user','content':prompt}
        body = {'model':model,'messages':[message],'stream':False}
        if openai:
            body['max_completion_tokens' if protocol == 'openai' else 'max_tokens']=128
        else:
            body['keep_alive']=keep_alive(p)
            body['options']={'num_predict':128,'num_ctx':p['context']}
        if not vision:
            body['tools']=[{'type':'function','function':tool}]
        elif openai:
            message['content']=[{'type':'text','text':prompt},
                                {'type':'image_url','image_url':{'url':'data:image/png;base64,'+image}}]
        else:
            message['images']=[image]
        data = _request(p,key,'/chat/completions' if openai else '/api/chat',body,deadline)
        result = data['choices'][0]['message'] if openai else data['message']
        answer = result['content'] if vision else result['tool_calls'][0]['function']['name']
    else:
        raise AIError('capability')
    if vision and answer.strip().lower().strip('. ') != 'blue' or not vision and answer != 'books_probe':
        raise AIError('capability')
