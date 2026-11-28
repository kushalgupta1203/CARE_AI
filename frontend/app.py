# ruff: noqa: SIM102, SIM117 (nested Streamlit form/button blocks read better unmerged)
"""CARE AI Streamlit frontend. Talks only to the FastAPI backend.
Run:  streamlit run frontend/app.py      (API URL from CARE_API_URL, default http://localhost:8000)
"""
from __future__ import annotations

import streamlit as st
from utils import api
from utils.ui import agent_legend, safe
from views import customer, staff

st.set_page_config(page_title="CARE AI", page_icon="🛟", layout="wide")

DEMO_PASSWORD = "Demo12345"
DEMO_ACCOUNTS = [
    ("🙋 Customer", "customer1@care.demo", "Submit and track grievances."),
    ("🧑‍💼 Support agent", "agent1@care.demo",
     "Review tickets, see what the AI agents did, approve or reject."),
    ("🛠️ Admin", "admin@care.demo",
     "Everything a support agent can do, plus documents, assignment, analytics and audit log."),
]

ROLE_GUIDE = {
    "customer": [
        "**Submit**: describe a problem. Examples are one click away.",
        "**My tickets**: follow progress, reply when asked, rate or reopen.",
        "The AI prepares a solution. A human approves it before anything is applied.",
    ],
    "support_agent": [
        "**Ticket queue**: click a row to open a ticket.",
        "**AI review** tab: see what each agent did, then approve or reject.",
        "**AI approvals**: everything waiting for a human decision.",
        "**Documents** and **Analytics** are read-only for you.",
    ],
    "admin": [
        "Everything a support agent can do.",
        "**Assign** tickets and approve refunds above the staff limit.",
        "**Documents**: upload policies, re-index search.",
        "**Audit log** and per-agent performance are admin only.",
    ],
}


def _demo_login(email: str) -> None:
    try:
        api.login(email, DEMO_PASSWORD)
    except api.ApiError as exc:
        st.session_state["login_error"] = exc.message


def login_view() -> None:
    st.title("🛟 CARE AI")
    st.caption("Customer Assistance & Resolution Engine. AI agents prepare the answer, "
               "humans make the decision.")
    left, right = st.columns([3, 2])
    with left:
        tab_in, tab_up = st.tabs(["Log in", "Register"])
        with tab_in, st.form("login"):
            email = st.text_input("Email", help="The email you registered with.")
            password = st.text_input("Password", type="password",
                                     help="Your password. It is never shown or logged.")
            if st.form_submit_button("Log in", type="primary", help="Sign in to CARE AI."):
                try:
                    api.login(email.strip(), password)
                    st.rerun()
                except api.ApiError as exc:
                    st.error(exc.message)
        with tab_up:
            with st.form("register"):
                name = st.text_input("Full name")
                email = st.text_input("Email", key="reg_email")
                phone = st.text_input("Phone (optional)")
                password = st.text_input("Password", type="password", key="reg_pw",
                                         help="8+ characters with at least one letter and "
                                              "one digit")
                if st.form_submit_button("Create account",
                                         help="New accounts are customer accounts."):
                    if safe(lambda: api.register(email.strip(), password, name.strip(),
                                                 phone.strip()) or True):
                        st.success("Account created. You can log in now.")
    with right:
        with st.container(border=True):
            st.markdown("#### Demo accounts",
                        help="One click sign-in with the seeded demo users (password "
                             f"{DEMO_PASSWORD}). For demonstrations only.")
            st.caption("Pick a role to explore that interface.")
            for label, email, hint in DEMO_ACCOUNTS:
                st.button(label, key=f"demo_{email}", width="stretch", help=f"{hint}\n\n{email}",
                          on_click=_demo_login, args=(email,))
            if err := st.session_state.pop("login_error", None):
                st.error(err)


def logout_view() -> None:
    api.logout()
    st.rerun()


def navigation(user: dict):
    role = user["role"]
    account = [st.Page(logout_view, title="Log out", icon="🚪", url_path="logout")]
    if role == "customer":
        return {
            "Grievances": [
                st.Page(customer.submit_page, title="Submit", icon="📝", url_path="submit"),
                st.Page(customer.tickets_page, title="My tickets", icon="🎫", url_path="tickets",
                        default=True),
            ],
            "Account": account,
        }
    pages = {
        "Support": [
            st.Page(staff.queue_page, title="Ticket queue", icon="🎫", url_path="queue",
                    default=True),
            st.Page(staff.approvals_page, title="AI approvals", icon="⏳", url_path="approvals"),
            st.Page(staff.documents_page, title="Documents", icon="📚", url_path="documents"),
            st.Page(staff.analytics_page, title="Analytics", icon="📊", url_path="analytics"),
        ],
        "Account": account,
    }
    if role == "admin":
        pages["Admin"] = [st.Page(staff.audit_page, title="Audit log", icon="🧾",
                                  url_path="audit")]
    return pages


user = api.current_user()
if not user:
    login_view()
else:
    with st.sidebar:
        st.write(f"**{user['full_name']}**")
        st.caption(user["role"].replace("_", " "))
        with st.popover("❓ What can I do here?", width="stretch",
                        help="A short guide for your role"):
            for line in ROLE_GUIDE.get(user["role"], []):
                st.markdown(f"- {line}")
        if user["role"] != "customer":
            agent_legend()
    st.navigation(navigation(user)).run()
