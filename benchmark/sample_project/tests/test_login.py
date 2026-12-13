from app.auth.login import login


def test_login_ok():
    assert login("alice", "pass1") is not None
