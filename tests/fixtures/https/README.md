These certificates and server private key are public, disposable test fixtures.
They serve only a loopback HTTPS server and are never application credentials.
Tests explicitly trust ca.pem in their temporary SSL context; system trust is unchanged.
The Android staging allowlist excludes tests and these fixture files.
