# Security

Do not report secrets, credentials or account data in a public issue. Remove sensitive values from logs before sharing them.

This Community Edition is research software and should not be used as a production trading, brokerage or security boundary. CRC-16 is an integrity check for accidental corruption; it is not cryptographic authentication.

The legacy dashboard is unauthenticated and is not an Internet-facing service.
Studio is a separate authenticated loopback interface; its token and filesystem
trust assumptions do not turn it into a general security boundary. Custom
transports are trusted local Python, not sandboxed plugins. Capture/evidence
hashes verify integrity, not authorship. Explicit encoded-byte limits are not
process-RSS guarantees; cancellation cannot kill arbitrary blocking extensions.
Do not share local paths or sensitive exception details without review.
