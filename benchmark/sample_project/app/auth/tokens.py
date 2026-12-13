import time


def make_token(user_id):
    return f"token-{user_id}-{int(time.time())}"


def verify_token(token):
    return token.startswith("token-")
