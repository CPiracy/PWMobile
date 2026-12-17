# Local client API

This opt-in HTTPS listener is for the project's own client exercises. Start with
a dedicated SQLite file containing a registered test account. The process binds
to loopback. Keep the world, private inputs and configuration outside the CDN
directory. The [Android lesson](../../research/morphe-api-lab.md) prepares a
disposable account on its own.

## Enable the listener

```toml
[server]
database = "world.db"
api_port = 8060
allow_registration = false

[server.client]
name = "Moon Harbor"
access_seconds = 3600
refresh_seconds = 2592000
challenge_seconds = 120
attempt_limit = 10
cooldown_seconds = 60

[scenario.inputs]
tls_cert = "operator/chain.pem"
tls_key = "operator/server.key"
```

Save the example as `local.toml` and run `uv run --locked pwm --config local.toml`
from `prototype`. Paths in TOML resolve relative to their source documents. Use
a certificate whose subject alternative names cover the actual address. The
example omits the optional game listener. Add a game port, scene and wire
settings for the ticket exercise. The [server guide](../README.md) lists the
corresponding flags.

The client API requires a TLS certificate and private key. It refuses
registration, preconfigured access keys and `PWM_LAB_ACCESS_KEY`. Leave
`[server.client]` out for the original diagnostic interface. The diagnostic
interface refuses worlds with enrolled second factors.

## Operator inputs

Set these optional environment variables to absolute paths. Leave them unset
when the feature is unused. Do not copy their contents into the shared
configuration, source tree, backups of the exercise or served resources.

| Variable | File |
| --- | --- |
| `PWM_CLIENT_CA_FILE` | One public self-issued root CA in PEM format. Supply only the certificate. |
| `PWM_CLIENT_FACTORS_FILE` | Restricted TOML file with one nonempty `[totp]` table. Each key is a registered account ID. Its value is that account's externally provisioned Base32 seed of at least 20 bytes. |

Keep the second file readable only by the operator and the server. Set up
the authenticator outside the client. Initial enrollment revokes earlier
password-only sessions for that account. The database remembers enrollment
and the last accepted time step. A subsequent launch without a required factor
fails. Enrollment removal and administrative reset have no public endpoint.

Publishing a CA over HTTPS does not establish trust in it. A new client needs
a system-trusted chain or a separately verified private root before sending
an HTTP request. Follow the [independent fingerprint check](../../research/morphe-trust-lab.md)
for the private-root exercise.

## Fixed routes

The client obtains the server name through HTTPS before entering account
details. All JSON responses and the optional public PEM use `Cache-Control: no-store`. Use a JSON object in each POST body except on the ticket route.
For protected requests set `Authorization: Bearer <access_token>`.

| Request | Input | Success |
| --- | --- | --- |
| `GET /server` | None | 200 with only `server_name` |
| `GET /server/ca` | None | 200 with public PEM when supplied, otherwise 404 |
| `POST /session` | `account_id`, `password`, optional boolean `remember` | 201 with grants, or 202 with only `challenge_id` and `expires_in` |
| `POST /session/totp` | `challenge_id`, six-digit string `code` | 201 with grants, using the original remember choice |
| `POST /session/refresh` | `refresh_token` | 200 with rotated grants |
| `POST /session/ticket` | Bearer, empty body | 201 with `ticket` and `expires_in`, or 503 if gameplay is unavailable |
| `DELETE /session` | Bearer | 204 with no body |

Grants contain `access_token`, `expires_in` in seconds and, for remembered
logins only, `refresh_token`. Clients should serialize refresh requests on each
device. An ordinary network failure should retain the local continuation. If
the server committed a rotation but its response was lost, retrying the spent
token revokes the affected device and requires a fresh login. This conservative
choice follows the [reuse detection model in RFC 9700 §4.14](https://www.rfc-editor.org/rfc/rfc9700.html#section-4.14).
The API uses its own JSON contract.

A sign-in grants one independent device identity. A new ticket replaces that
device's previous pending ticket. The existing game continues during sign-in,
renewal and ticket issuance on another device. Only successful TCP admission
replaces the active connection. The displaced device can request a ticket
again after an explicit play action. Logging out affects just that device.

## Errors and limits

A 401 response has an `error` field. `invalid_credentials` leaves the client on
the password form. `invalid_code` permits retry until the challenge expires.
`invalid_challenge` or `invalid_refresh` requires a fresh login. A rate limit
returns 429. Repeated attempts are counted in process memory, with separate
password and code budgets. Restarting clears the attempt counters and
pending challenges. The [RFC 6238](https://www.rfc-editor.org/rfc/rfc6238.html#section-5.2)
profile uses the current 30-second step. A consumed step stays unavailable
after restart.

This is a local integration test interface. Public deployment would require
an operational enrollment and recovery procedure, durable abuse controls,
protection for the game transport and review of the target client. The
[server tests](../tests/api/test_client_api.py) use disposable data.
