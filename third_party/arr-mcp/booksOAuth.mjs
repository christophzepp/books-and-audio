// Keep arr-mcp's pinned jose verifier and its issuer, audience, expiry and algorithm checks.
// Books & Audio additionally binds the verified client and user to one read-only account.
import { oauthVerifier, JwksUnavailable } from './src/mcp/oauthVerifier.ts';
import { decodeJwt } from 'jose';
import { readFileSync } from 'node:fs';

try {
    const {policy, token} = JSON.parse(readFileSync(0,'utf8'));
    const info = await oauthVerifier(policy).verifyAccessToken(token);
    const claims=decodeJwt(token);
    if (claims.sub!==policy.subject || claims.client_id!==policy.client || !info.scopes.includes(policy.scope)) throw Error();
    process.stdout.write(JSON.stringify({ok:true,expires:info.expiresAt}));
} catch (error) {
    process.stdout.write(JSON.stringify({ok:false,offline:error instanceof JwksUnavailable}));
}
