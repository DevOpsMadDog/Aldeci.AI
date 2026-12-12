"""Checks only the disposable first-login and restored volumes in Docker CI."""

import json
import os
import sys
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

ORIGIN = "http://127.0.0.1:8000"
OPENER = build_opener(ProxyHandler({}))


def login(expected, password, replacement=None):
    body = {"email": "admin", "password": password}
    if replacement:
        body["new_password"] = replacement
    request = Request(
        ORIGIN + "/api/v1/auth/login",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "Origin": ORIGIN},
    )
    try:
        result = OPENER.open(request, timeout=15)
    except HTTPError as exc:
        result = exc
    with result:
        assert result.status == expected, (expected, result.status)
        data = json.load(result)
        if expected != 200:
            assert "access_token" not in data and "refresh_token" not in data
            return
        assert data["user"]["email"] == data["user"]["role"] == "admin"
        auth = {"Authorization": "Bearer " + data["access_token"]}
        with OPENER.open(
            Request(ORIGIN + "/api/v1/auth/me", headers=auth), timeout=15
        ) as me:
            assert json.load(me)["id"] == data["user"]["id"]
        with OPENER.open(
            Request(ORIGIN + "/api/v1/findings/console/metadata/handoff", headers=auth),
            timeout=15,
        ) as gate:
            assert json.load(gate)["reason"] == "no_approved_policy"


if __name__ == "__main__":
    new = os.environ["ALDECI_DISPOSABLE_QA_PASSWORD"]
    if sys.argv[1] == "setup":
        login(428, "admin")
        login(200, "admin", new)
    else:
        assert sys.argv[1] == "restored"
    login(401, "admin")
    login(200, new)
    print("Local identity, password replacement and handoff API verified:", sys.argv[1])
