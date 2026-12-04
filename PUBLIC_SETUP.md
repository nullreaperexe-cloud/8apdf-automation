# Protected public-repository migration

Do not make this repository public until the owner has audited **all prior Git history, Actions logs, artifacts, and caches**. Prior private workflows cached exact source locators and emitted detailed reports. Switching visibility can expose historical material. Delete sensitive old runs/artifacts and all `state-v1-` caches, and rotate any potentially exposed credentials. A code commit cannot retroactively hide historical material. Preserve needed recovery data in a private location before cleanup.

The existing private workflow remains functional. The new `public-sync.yml` is fail-closed by default. Before enabling it:

1. Protect main against untrusted pushes and require reviewed workflow changes; do not run fork/PR code with secrets.
2. In Settings > Environments create `production-sync`, restrict deployment branches to main, and move existing runtime secrets to that environment. Remove duplicate repository-level runtime secrets after cutover. Do not enable debug logging.
3. Generate a new independent Fernet key locally: `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`. Add it as environment secret `SYNC_STATE_KEY`. Never paste into commits, logs, or chats.
4. Ensure the Drive backup folder is private; verify school authorization for publishing shared materials. Never publish private notices.
5. The server-side public OIDC path must be enabled explicitly by an administrator after verification of the environment and cleanup, using the Supabase Edge Function secret `ALLOW_PUBLIC_EDUSECURE_SYNC=1`. It must restrict repository ID, owner, main, workflow path, visibility, allowed event and signed environment claim. Keep the existing private authorization unchanged until then.
6. Set repository variable `PUBLIC_SYNC_READY=1` only after cleanup and authorization. Make the repo public and dispatch a read-only audit first; verify count-only logs and encrypted cache. Then dispatch normal mode.

Public workflow never restores the old plaintext cache. Only authenticated ciphertext is cached; only numeric counts are published. Child process output is suppressed and progress is numeric. Secrets are not exposed to pull-request jobs. The public mode has not been exercised against live services. If cleanup or the server gate is incomplete, keep private mode or use a separate private executor.
