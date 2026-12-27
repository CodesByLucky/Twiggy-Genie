# Security

This hackathon application simulates orders and payments. The evaluator-token endpoint intentionally creates isolated demo accounts. Real-service adoption requires an appropriate account policy, ingress request limits, monitoring and deployment access controls.

## Reporting

Report vulnerabilities privately to the repository owner through GitHub. Use the Security tab if private vulnerability reporting is available. A public issue can request a private contact channel without disclosing exploit details. Do not publish credentials, personal information or a working attack against the live application.

## Credentials and capabilities

Keep credentials in process environment variables or a host secret store. Environment files, databases, deployment metadata and generated test artifacts are excluded from this repository. Revoke exposed credentials before removing them from history.

Active group links are temporary capabilities. The host can revoke them, and checkout closes them. Placement requires host authentication and an approved, fresh preview.
