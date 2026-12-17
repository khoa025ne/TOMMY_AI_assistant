# Tommy Server Secrets Directory

NEVER commit real API keys, tokens, `.dpapi` blobs, or `.env` files to Git.

## Creating the XAH API key secret on the Linux VPC host

```bash
install -d -m 700 /opt/tommy/secrets
printf '%s' 'REPLACE_WITH_REAL_KEY' > /opt/tommy/secrets/xah_api_key
chown 10001:10001 /opt/tommy/secrets/xah_api_key
chmod 400 /opt/tommy/secrets/xah_api_key
```

- UID/GID `10001:10001` matches the non-root `tommy` user inside the container.
- Never `chmod 644` or `chmod 777` a secret file.
- If running with `TOMMY_MODEL_LIVE_APPROVED=0` (no-AI mode), an empty or absent key file will leave `/readyz` cleanly reporting `model_credential_ready: false` while local/deterministic capabilities continue operating.
