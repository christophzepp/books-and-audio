// Pinned arr-mcp verifier. The verified subject and client must match one local profile.
import { oauthVerifier, JwksUnavailable } from './src/mcp/oauthVerifier.ts';
import { decodeJwt } from 'jose';
import { readFileSync } from 'node:fs';

try {
    const {policy, token, test} = JSON.parse(readFileSync(0,'utf8'));
    if (test) {
        const {probeJwks} = await import('./src/web/jwksProbe.ts');
        const result = await probeJwks(policy.jwks_uri);
        const keys = result.keys.slice(0, 64).map(k => ({kid:k.kid.slice(0,120),alg:k.alg.slice(0,32),usable:!k.refused}));
        process.stdout.write(JSON.stringify({ok:result.ok,outcome:result.outcome,keys,total:result.keys.length}));
    } else {
        const info = await oauthVerifier(policy).verifyAccessToken(token);
        const claims = decodeJwt(token);
        if (claims.sub !== policy.subject || claims.client_id !== policy.client) throw Error();
        const destructive = !!policy.deletion && info.scopes.includes(policy.delete_scope);
        const write = destructive || !!policy.write_scope && info.scopes.includes(policy.write_scope);
        const ok = write || info.scopes.includes(policy.scope);
        process.stdout.write(JSON.stringify({ok, expires:info.expiresAt, write, destructive, insufficient:!ok}));
    }
} catch (error) {
    process.stdout.write(JSON.stringify({ok:false,offline:error instanceof JwksUnavailable}));
}
