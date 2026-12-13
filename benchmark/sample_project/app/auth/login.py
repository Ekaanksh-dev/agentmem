from app.users.models import find_user
from app.auth.tokens import make_token


def login(username, password):
    user = find_user(username)
    if user and user["password"] == password:
        return make_token(user["id"])
    return None
