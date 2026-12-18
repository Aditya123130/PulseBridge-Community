# Security

## Reporting a vulnerability

Report suspected vulnerabilities **privately** through GitHub's private vulnerability
reporting:
1. Go to the repository's **Security** tab.
2. Choose **Report a vulnerability**, or open
   <https://github.com/Aditya123130/PulseBridge-Community/security/advisories/new>.

Include:
- the affected version or commit;
- your platform;
- steps to reproduce;
- the impact you observed.

Please do not open a public issue for an unfixed vulnerability.

This is a single-maintainer research project. Reports are handled on a best-effort
basis, with no guaranteed response time.

Do not post secrets, credentials or account data in any issue. Remove sensitive values
from logs before sharing them.

## Supported versions

| Version | Security fixes |
|---|---|
| 8.4.x (latest release) | Yes, on a best-effort basis |
| 8.3 and earlier | No; please upgrade |

A fix that needs code changes is released as described in the
[maintenance policy](docs/ROADMAP.md#maintenance-policy).

## Security boundaries

This Community Edition is research software. Do not use it as a production trading,
brokerage or security boundary. CRC-16 is an integrity check for accidental
corruption; it is not cryptographic authentication.

- **Dashboard:** the legacy dashboard is unauthenticated and is not an Internet-facing
  service.
- **Studio:** a separate, authenticated loopback interface. Its token and filesystem
  trust assumptions do not turn it into a general security boundary.
- **Custom transports:** trusted local Python, not sandboxed plugins.
- **Hashes:** capture and evidence hashes verify integrity, not authorship.
- **Resource limits:** explicit encoded-byte limits are not process-RSS guarantees.
- **Cancellation:** cannot kill arbitrary blocking extensions.
- **Native engine:** the native capture library is loaded only from the installed
  package. Its private C interface is version-checked; it is not a public API.

Do not share local paths or sensitive exception details without review.
