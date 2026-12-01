Put your own certificate here as `cert.pem` (full chain) and `key.pem`, then set
`AIWERKSTATT_TLS=/certs/cert.pem /certs/key.pem` in `.env`. Without them the TLS sidecar uses its own local
certificate authority. Never commit real keys: everything except this file is ignored by git.
