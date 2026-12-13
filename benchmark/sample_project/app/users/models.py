USERS = [
    {"id": 1, "name": "alice", "password": "pass1"},
    {"id": 2, "name": "bob", "password": "pass2"},
]


def find_user(username):
    for u in USERS:
        if u["name"] == username:
            return u
    return None
