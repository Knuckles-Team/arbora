# Sign-in routes

Seam between the browser boundary of the door and the console that shows the sign-in, second-factor and password pages.

Provider: arbora ARBORA-IDENTITY-R006.5
Consumer: overstory OVERSTORY-IDENTITY-R005

## Wire shape

- Types: <string>, <strings> (a list), <boolean> and <integer> name a type; every other value is exact. An answer has exactly the listed fields.
- Session: none: no session cookie may be sent; optional: works without one; waiting: a sign-in that waits for its factor; signed_in: a complete session.
- Proof: Every POST needs Content-Type application/json, the exact Origin and exactly the listed request fields. Every POST with a session cookie, except one with session none, also needs X-CSRF-Token.
- Methods: The values are totp, webauthn and recovery.
- Not covered here: the provider redirects /auth/oidc/* and /auth/saml/acs and the discovery documents.

```json
{
  "routes": {
    "POST /auth/login": {
      "session": "none",
      "request": {
        "username": "<string>",
        "password": "<string>"
      },
      "answers": [
        {
          "status": 200,
          "body": {
            "outcome": "ok",
            "csrf_token": "<string>"
          }
        },
        {
          "status": 200,
          "body": {
            "outcome": "mfa_required",
            "second_factor_required": true,
            "methods": "<strings>",
            "csrf_token": "<string>"
          }
        },
        {
          "status": 403,
          "body": {
            "outcome": "mfa_enrollment_required",
            "error": "MFA_ENROLLMENT_REQUIRED",
            "second_factor_required": true,
            "methods": "<strings>",
            "csrf_token": "<string>"
          }
        },
        {
          "status": 401,
          "body": {
            "error": "Authentication required"
          }
        },
        {
          "status": 503,
          "body": {
            "error": "Identity unavailable"
          }
        }
      ]
    },
    "POST /auth/logout": {
      "session": "signed_in or waiting",
      "request": {},
      "answers": [
        {
          "status": 204,
          "body": null
        },
        {
          "status": 200,
          "body": {
            "end_session_url": "<string>"
          }
        },
        {
          "status": 401,
          "body": {
            "error": "Authentication required"
          }
        },
        {
          "status": 503,
          "body": {
            "error": "Identity unavailable"
          }
        }
      ]
    },
    "GET /auth/session": {
      "session": "optional",
      "request": null,
      "answers": [
        {
          "status": 200,
          "body": {
            "authenticated": false,
            "mode": "local",
            "roles": [],
            "webui_role": null
          }
        },
        {
          "status": 200,
          "body": {
            "authenticated": false,
            "mode": "local",
            "roles": [],
            "webui_role": null,
            "second_factor_required": true,
            "methods": "<strings>",
            "csrf_token": "<string>"
          }
        },
        {
          "status": 200,
          "body": {
            "authenticated": true,
            "mode": "local",
            "csrf_token": "<string>",
            "subject": "<string>",
            "tenant": "<string>",
            "roles": "<strings>",
            "webui_role": "<string>"
          }
        },
        {
          "status": 401,
          "body": {
            "error": "Authentication required"
          }
        },
        {
          "status": 503,
          "body": {
            "error": "Identity unavailable"
          }
        }
      ]
    },
    "GET /auth/mfa/status": {
      "session": "signed_in",
      "request": null,
      "answers": [
        {
          "status": 200,
          "body": {
            "methods": "<strings>",
            "required": "<boolean>",
            "enrollment_enabled": "<boolean>"
          }
        },
        {
          "status": 503,
          "body": {
            "error": "UNAVAILABLE"
          }
        },
        {
          "status": 401,
          "body": {
            "error": "Authentication required"
          }
        },
        {
          "status": 503,
          "body": {
            "error": "Identity unavailable"
          }
        }
      ]
    },
    "POST /auth/mfa/totp/verify": {
      "session": "waiting",
      "request": {
        "code": "<string>"
      },
      "answers": [
        {
          "status": 200,
          "body": {
            "outcome": "ok",
            "csrf_token": "<string>"
          }
        },
        {
          "status": 200,
          "body": {
            "outcome": "ok",
            "csrf_token": "<string>",
            "recovery_ready": "<boolean>"
          }
        },
        {
          "status": 400,
          "body": {
            "error": "MFA_CODE_INVALID"
          }
        },
        {
          "status": 403,
          "body": {
            "error": "IDENTITY_NOT_FOUND"
          }
        },
        {
          "status": 403,
          "body": {
            "error": "IDENTITY_REPLAY"
          }
        },
        {
          "status": 503,
          "body": {
            "error": "UNAVAILABLE"
          }
        },
        {
          "status": 401,
          "body": {
            "error": "Authentication required"
          }
        },
        {
          "status": 503,
          "body": {
            "error": "Identity unavailable"
          }
        }
      ]
    },
    "POST /auth/mfa/recovery": {
      "session": "waiting",
      "request": {
        "code": "<string>"
      },
      "answers": [
        {
          "status": 200,
          "body": {
            "outcome": "ok",
            "csrf_token": "<string>"
          }
        },
        {
          "status": 400,
          "body": {
            "error": "IDENTITY_NOT_FOUND"
          }
        },
        {
          "status": 400,
          "body": {
            "error": "MFA_CODE_INVALID"
          }
        },
        {
          "status": 403,
          "body": {
            "error": "IDENTITY_NOT_FOUND"
          }
        },
        {
          "status": 403,
          "body": {
            "error": "IDENTITY_REPLAY"
          }
        },
        {
          "status": 503,
          "body": {
            "error": "UNAVAILABLE"
          }
        },
        {
          "status": 401,
          "body": {
            "error": "Authentication required"
          }
        },
        {
          "status": 503,
          "body": {
            "error": "Identity unavailable"
          }
        }
      ]
    },
    "POST /auth/mfa/webauthn/begin": {
      "session": "waiting",
      "request": {},
      "answers": [
        {
          "status": 200,
          "body": {
            "challenge_id": "<string>",
            "options": "<object>"
          }
        },
        {
          "status": 400,
          "body": {
            "error": "MFA_CODE_INVALID"
          }
        },
        {
          "status": 403,
          "body": {
            "error": "IDENTITY_NOT_FOUND"
          }
        },
        {
          "status": 403,
          "body": {
            "error": "IDENTITY_REPLAY"
          }
        },
        {
          "status": 503,
          "body": {
            "error": "UNAVAILABLE"
          }
        },
        {
          "status": 401,
          "body": {
            "error": "Authentication required"
          }
        },
        {
          "status": 503,
          "body": {
            "error": "Identity unavailable"
          }
        }
      ]
    },
    "POST /auth/mfa/webauthn/finish": {
      "session": "waiting",
      "request": {
        "challenge_id": "<string>",
        "credential_id": "<string>",
        "client_data_json": "<string>",
        "authenticator_data": "<string>",
        "signature": "<string>"
      },
      "answers": [
        {
          "status": 200,
          "body": {
            "outcome": "ok",
            "csrf_token": "<string>"
          }
        },
        {
          "status": 400,
          "body": {
            "error": "MFA_CODE_INVALID"
          }
        },
        {
          "status": 403,
          "body": {
            "error": "IDENTITY_NOT_FOUND"
          }
        },
        {
          "status": 403,
          "body": {
            "error": "IDENTITY_REPLAY"
          }
        },
        {
          "status": 503,
          "body": {
            "error": "UNAVAILABLE"
          }
        },
        {
          "status": 401,
          "body": {
            "error": "Authentication required"
          }
        },
        {
          "status": 503,
          "body": {
            "error": "Identity unavailable"
          }
        }
      ]
    },
    "POST /auth/mfa/totp/enroll": {
      "session": "signed_in or waiting without a factor",
      "request": {},
      "answers": [
        {
          "status": 200,
          "body": {
            "provisioning_uri": "<string>",
            "recovery_codes": "<strings>",
            "expires_in": "<integer>"
          }
        },
        {
          "status": 400,
          "body": {
            "error": "MFA_CODE_INVALID"
          }
        },
        {
          "status": 403,
          "body": {
            "error": "MFA_ENROLLMENT_DISABLED"
          }
        },
        {
          "status": 403,
          "body": {
            "error": "MFA_STALE"
          }
        },
        {
          "status": 409,
          "body": {
            "error": "MFA_ALREADY_ENROLLED"
          }
        },
        {
          "status": 503,
          "body": {
            "error": "UNAVAILABLE"
          }
        },
        {
          "status": 401,
          "body": {
            "error": "Authentication required"
          }
        },
        {
          "status": 503,
          "body": {
            "error": "Identity unavailable"
          }
        }
      ]
    },
    "POST /auth/mfa/totp/confirm": {
      "session": "signed_in or waiting without a factor",
      "request": {
        "code": "<string>"
      },
      "answers": [
        {
          "status": 200,
          "body": {
            "outcome": "ok",
            "recovery_ready": "<boolean>"
          }
        },
        {
          "status": 200,
          "body": {
            "outcome": "mfa_required",
            "second_factor_required": true,
            "methods": "<strings>",
            "csrf_token": "<string>"
          }
        },
        {
          "status": 400,
          "body": {
            "error": "MFA_CODE_INVALID"
          }
        },
        {
          "status": 403,
          "body": {
            "error": "IDENTITY_NOT_FOUND"
          }
        },
        {
          "status": 403,
          "body": {
            "error": "IDENTITY_REPLAY"
          }
        },
        {
          "status": 403,
          "body": {
            "error": "MFA_ENROLLMENT_DISABLED"
          }
        },
        {
          "status": 403,
          "body": {
            "error": "ENROLLMENT_EXPIRED"
          }
        },
        {
          "status": 409,
          "body": {
            "error": "MFA_ALREADY_ENROLLED"
          }
        },
        {
          "status": 503,
          "body": {
            "error": "UNAVAILABLE"
          }
        },
        {
          "status": 401,
          "body": {
            "error": "Authentication required"
          }
        },
        {
          "status": 503,
          "body": {
            "error": "Identity unavailable"
          }
        }
      ]
    },
    "POST /auth/mfa/totp/disable": {
      "session": "signed_in",
      "request": {
        "code": "<string>"
      },
      "answers": [
        {
          "status": 200,
          "body": {
            "outcome": "ok"
          }
        },
        {
          "status": 400,
          "body": {
            "error": "MFA_CODE_INVALID"
          }
        },
        {
          "status": 403,
          "body": {
            "error": "IDENTITY_NOT_FOUND"
          }
        },
        {
          "status": 403,
          "body": {
            "error": "IDENTITY_REPLAY"
          }
        },
        {
          "status": 503,
          "body": {
            "error": "UNAVAILABLE"
          }
        },
        {
          "status": 401,
          "body": {
            "error": "Authentication required"
          }
        },
        {
          "status": 503,
          "body": {
            "error": "Identity unavailable"
          }
        }
      ]
    },
    "POST /auth/mfa/recovery-codes": {
      "session": "signed_in",
      "request": {},
      "answers": [
        {
          "status": 200,
          "body": {
            "recovery_codes": "<strings>"
          }
        },
        {
          "status": 400,
          "body": {
            "error": "INVALID_REQUEST"
          }
        },
        {
          "status": 403,
          "body": {
            "error": "MFA_STALE"
          }
        },
        {
          "status": 503,
          "body": {
            "error": "UNAVAILABLE"
          }
        },
        {
          "status": 401,
          "body": {
            "error": "Authentication required"
          }
        },
        {
          "status": 503,
          "body": {
            "error": "Identity unavailable"
          }
        }
      ]
    },
    "POST /auth/register": {
      "session": "optional",
      "request": {
        "username": "<string>",
        "password": "<string>"
      },
      "answers": [
        {
          "status": 202,
          "body": {
            "outcome": "accepted"
          }
        },
        {
          "status": 400,
          "body": {
            "error": "INVALID_REQUEST"
          }
        },
        {
          "status": 422,
          "body": {
            "error": "PASSWORD_POLICY_FAILED"
          }
        },
        {
          "status": 401,
          "body": {
            "error": "Authentication required"
          }
        },
        {
          "status": 503,
          "body": {
            "error": "Identity unavailable"
          }
        }
      ]
    },
    "POST /auth/password/change": {
      "session": "signed_in",
      "request": {
        "current": "<string>",
        "new": "<string>"
      },
      "answers": [
        {
          "status": 204,
          "body": null
        },
        {
          "status": 400,
          "body": {
            "error": "INVALID_REQUEST"
          }
        },
        {
          "status": 422,
          "body": {
            "error": "PASSWORD_POLICY_FAILED"
          }
        },
        {
          "status": 401,
          "body": {
            "error": "Authentication required"
          }
        },
        {
          "status": 503,
          "body": {
            "error": "Identity unavailable"
          }
        }
      ]
    },
    "POST /auth/password/reset/request": {
      "session": "optional",
      "request": {
        "username": "<string>"
      },
      "answers": [
        {
          "status": 202,
          "body": {
            "outcome": "accepted"
          }
        },
        {
          "status": 400,
          "body": {
            "error": "INVALID_REQUEST"
          }
        },
        {
          "status": 401,
          "body": {
            "error": "Authentication required"
          }
        },
        {
          "status": 503,
          "body": {
            "error": "Identity unavailable"
          }
        }
      ]
    },
    "POST /auth/password/reset/confirm": {
      "session": "optional",
      "request": {
        "token": "<string>",
        "new_password": "<string>"
      },
      "answers": [
        {
          "status": 204,
          "body": null
        },
        {
          "status": 400,
          "body": {
            "error": "INVALID_REQUEST"
          }
        },
        {
          "status": 400,
          "body": {
            "error": "RESET_TOKEN_INVALID"
          }
        },
        {
          "status": 422,
          "body": {
            "error": "PASSWORD_POLICY_FAILED"
          }
        },
        {
          "status": 401,
          "body": {
            "error": "Authentication required"
          }
        },
        {
          "status": 503,
          "body": {
            "error": "Identity unavailable"
          }
        }
      ]
    }
  }
}
```

## Refusal codes

- Every `error` value above is closed. A wrong code and a held-back attempt answer alike.

## Authoritative types

- `arbora/identity/browser_runtime.py`, `arbora/identity/second_factor.py`, `arbora/identity/mfa_ceremonies.py`, `arbora/identity/account_ceremonies.py`.

## Test vectors

- `tests/identity/_auth_contract.py` reads the block above and holds every answer of the route tests against it.
