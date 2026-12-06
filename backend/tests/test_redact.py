import pytest

from app.triage.redact import MASK, redact

SECRETS = {
    "github_pat": "ghp_" + "Zx9Kq2Lm7Np4Rs1Tv6Wy3Ab8Cd5Ef0Gh2Ij4",
    "github_fine_grained": "github_pat_11ABCDEFG0" + "x7Y8z9" * 11,
    "github_app": "ghs_" + "Q1w2E3r4T5y6U7i8O9p0A1s2D3f4G5h6J7k8",
    "aws_access_key": "AKIAIOSFODNN7EXAMPLE",
    "google_api_key": "AIzaSyD-" + "1a2B3c4D5e6F7g8H9i0J1k2L3m4N5o6",
    "slack": "xoxb-123456789012-1234567890123-AbCdEfGhIjKlMnOpQrStUvWx",
    "stripe": "sk_live_" + "4eC39HqLyjWDarjtT1zdp7dc",
    "npm": "npm_" + "aB3dE6gH9jK2mN5pQ8sT1vW4yZ7bC0eF3hJ6",
    "jwt": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U",
}


@pytest.mark.parametrize("name", SECRETS)
def test_known_formats_are_redacted(name: str) -> None:
    secret = SECRETS[name]
    result = redact(f"step output: using {secret} to connect")
    assert secret not in result.text
    assert MASK in result.text
    assert result.count >= 1


@pytest.mark.parametrize(
    "line,secret",
    [
        ("DATABASE_URL=postgres://admin:s3cr3t-Pa55@db.internal:5432/app", "s3cr3t-Pa55"),
        ("export API_KEY=abcd1234efgh5678", "abcd1234efgh5678"),
        ('password: "hunter2hunter2"', "hunter2hunter2"),
        ("Authorization: Bearer abcdefghijklmnopqrstuvwxyz123456", "abcdefghijklmnopqrstuvwxyz123456"),
        (
            "aws_secret_access_key = wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
            "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
        ),
        ("-----BEGIN RSA PRIVATE KEY-----\nMIIEow\n-----END RSA PRIVATE KEY-----", "MIIEow"),
        ("random blob Xk9mQ2vL8nR4tY7wZ1aB5cD3eF6gH0jK2", "Xk9mQ2vL8nR4tY7wZ1aB5cD3eF6gH0jK2"),
    ],
)
def test_contextual_secrets_are_redacted(line: str, secret: str) -> None:
    assert secret not in redact(line).text


def test_known_values_are_redacted() -> None:
    assert "my-very-own-secret" not in redact("value my-very-own-secret here", ["my-very-own-secret"]).text


@pytest.mark.parametrize(
    "line",
    [
        "Download action repository 'actions/checkout@v4' (SHA:11bd71901bbe5b1630ceea73d27597364c9af683)",
        "FAILED tests/test_auth.py::test_login_with_token - assert 401 == 200",
        "/opt/hostedtoolcache/Python/3.12.7/x64/lib/python3.12/site-packages/_pytest/python.py:159",
        "token: ***",
        "Authorization: Bearer ***",
        "E   AssertionError: expected TokenExpiredError to be raised",
        "def test_divide_by_zero_raises_ZeroDivisionError():",
        "auth: required",
    ],
)
def test_useful_text_is_preserved(line: str) -> None:
    result = redact(line)
    assert result.text == line
    assert result.count == 0
