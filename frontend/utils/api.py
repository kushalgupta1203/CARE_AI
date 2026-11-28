"""Thin HTTP client for the CARE AI FastAPI backend. The frontend talks to nothing else."""

from __future__ import annotations

import os
from typing import Any

import requests
import streamlit as st

API_URL = os.environ.get("CARE_API_URL", "http://localhost:8000").rstrip("/")
TIMEOUT = 30


class ApiError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def _message(resp: requests.Response) -> str:
    try:
        body = resp.json()
    except ValueError:
        return f"HTTP {resp.status_code}"
    detail = body.get("detail", body.get("message", body)) if isinstance(body, dict) else body
    if isinstance(detail, list):  # FastAPI validation errors
        return "; ".join(f"{'.'.join(str(p) for p in d.get('loc', [])[1:])}: {d.get('msg')}"
                         for d in detail)
    if isinstance(detail, dict):
        return str(detail.get("message") or detail.get("error") or detail)
    return str(detail)


def _headers() -> dict[str, str]:
    token = st.session_state.get("access_token")
    return {"Authorization": f"Bearer {token}"} if token else {}


def _refresh() -> bool:
    refresh = st.session_state.get("refresh_token")
    if not refresh:
        return False
    try:
        r = requests.post(f"{API_URL}/auth/refresh", json={"refresh_token": refresh},
                          timeout=TIMEOUT)
    except requests.RequestException:
        return False
    if r.status_code != 200:
        return False
    _store_tokens(r.json())
    return True


def _store_tokens(tokens: dict[str, Any]) -> None:
    st.session_state["access_token"] = tokens["access_token"]
    st.session_state["refresh_token"] = tokens["refresh_token"]


def request(method: str, path: str, *, retry: bool = True, **kwargs: Any) -> Any:
    try:
        resp = requests.request(method, f"{API_URL}{path}", headers=_headers(),
                                timeout=TIMEOUT, **kwargs)
    except requests.RequestException as exc:
        raise ApiError(0, f"Cannot reach the API at {API_URL} ({type(exc).__name__})") from exc
    if resp.status_code == 401 and retry and st.session_state.get("refresh_token"):
        if _refresh():
            return request(method, path, retry=False, **kwargs)
        logout_local()
    if resp.status_code >= 400:
        raise ApiError(resp.status_code, _message(resp))
    if resp.status_code == 204 or not resp.content:
        return None
    if "application/json" in resp.headers.get("content-type", ""):
        return resp.json()
    return resp.content


def get(path: str, **params: Any) -> Any:
    return request("GET", path, params={k: v for k, v in params.items() if v not in (None, "")})


def post(path: str, json: Any = None, **kwargs: Any) -> Any:
    return request("POST", path, json=json, **kwargs)


def patch(path: str, json: Any = None) -> Any:
    return request("PATCH", path, json=json)


def delete(path: str) -> Any:
    return request("DELETE", path)


# ---- Session ---------------------------------------------------------------------------------
def login(email: str, password: str) -> None:
    tokens = request("POST", "/auth/login", json={"email": email, "password": password},
                     retry=False)
    _store_tokens(tokens)
    st.session_state["user"] = get("/users/me")


def register(email: str, password: str, full_name: str, phone: str | None) -> None:
    request("POST", "/auth/register", retry=False, json={
        "email": email, "password": password, "full_name": full_name, "phone": phone or None})


def logout_local() -> None:
    for key in ("access_token", "refresh_token", "user"):
        st.session_state.pop(key, None)


def logout() -> None:
    refresh = st.session_state.get("refresh_token")
    if refresh:
        try:
            request("POST", "/auth/logout", retry=False, json={"refresh_token": refresh})
        except ApiError:
            pass
    logout_local()


def current_user() -> dict[str, Any] | None:
    return st.session_state.get("user")
