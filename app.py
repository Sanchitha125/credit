import streamlit as st
import psycopg2
import psycopg2.extras
import psycopg2.errors
import hashlib
from datetime import datetime

# ─────────────────────────────────────────────
#  DB CONNECTION  (Supabase / PostgreSQL)
# ─────────────────────────────────────────────
def _connect():
    db_url = st.secrets["supabase"]["db_url"].strip()
    kwargs = {"connect_timeout": 10}
    if "sslmode=" not in db_url:
        kwargs["sslmode"] = "require"
    conn = psycopg2.connect(db_url, **kwargs)
    conn.autocommit = False
    return conn

@st.cache_resource
def get_pool():
    """Return a single persistent connection (psycopg2)."""
    return _connect()

def get_conn():
    try:
        conn = get_pool()
        if conn.closed:
            raise psycopg2.InterfaceError("Connection closed")
        with conn.cursor() as cur:
            cur.execute("SELECT 1")
        return conn
    except psycopg2.OperationalError as e:
        db_url = st.secrets["supabase"]["db_url"]
        if "db." in db_url and ".supabase.co" in db_url:
            st.error(
                "❌ Cannot reach Supabase Direct URL (`db.*.supabase.co`) from Streamlit Cloud "
                "because it is IPv6-only.\n\n"
                "**Fix:** In Supabase Dashboard → **Connect** (or **Project Settings → Database**), "
                "switch the method to **Session pooler** (or **Transaction pooler**) and copy that "
                "`pooler.supabase.com` URI into your Streamlit Cloud **Secrets**."
            )
            st.stop()
        st.cache_resource.clear()
        return _connect()
    except Exception:
        st.cache_resource.clear()
        return _connect()

def run(sql, params=(), fetch="none"):
    """Execute SQL and optionally fetch rows as dicts."""
    conn = get_conn()
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(sql, params)
        if fetch == "one":
            row = cur.fetchone()
            conn.commit()
            return dict(row) if row else None
        elif fetch == "all":
            rows = cur.fetchall()
            conn.commit()
            return [dict(r) for r in rows]
        else:
            conn.commit()

def run_returning(sql, params=()):
    """INSERT … RETURNING id  →  returns the new id."""
    conn = get_conn()
    with conn.cursor() as cur:
        cur.execute(sql, params)
        result = cur.fetchone()
        conn.commit()
        return result[0] if result else None

# ─────────────────────────────────────────────
#  AUTH HELPERS
# ─────────────────────────────────────────────
def hash_pw(pw):
    return hashlib.sha256(pw.encode()).hexdigest()

def register_user(username, password, bio):
    try:
        run(
            "INSERT INTO users (username, password, bio) VALUES (%s, %s, %s)",
            (username.strip(), hash_pw(password), bio)
        )
        return True, "Account created! You start with 100 credits 🎉"
    except psycopg2.errors.UniqueViolation:
        get_conn().rollback()
        return False, "Username already taken."
    except Exception as e:
        get_conn().rollback()
        return False, str(e)

def login_user(username, password):
    return run(
        "SELECT * FROM users WHERE username=%s AND password=%s",
        (username.strip(), hash_pw(password)),
        fetch="one"
    )

def get_user(user_id):
    return run("SELECT * FROM users WHERE id=%s", (user_id,), fetch="one")

def search_users(query, current_id):
    return run(
        "SELECT id, username, bio, credits FROM users WHERE username ILIKE %s AND id != %s",
        (f"%{query}%", current_id),
        fetch="all"
    )

def update_bio(user_id, bio):
    run("UPDATE users SET bio=%s WHERE id=%s", (bio, user_id))

# ─────────────────────────────────────────────
#  CONNECTION HELPERS
# ─────────────────────────────────────────────
def send_connection(from_id, to_id):
    existing = run(
        "SELECT status FROM connections WHERE (user_a=%s AND user_b=%s) OR (user_a=%s AND user_b=%s)",
        (from_id, to_id, to_id, from_id),
        fetch="one"
    )
    if existing:
        return False, "Connection already exists or is pending."
    try:
        run(
            "INSERT INTO connections (user_a, user_b, status) VALUES (%s, %s, 'pending')",
            (from_id, to_id)
        )
        log_activity(to_id, "You have a new connection request! 📬")
        return True, "Connection request sent!"
    except psycopg2.errors.UniqueViolation:
        get_conn().rollback()
        return False, "Connection already exists."

def respond_connection(conn_id, accept: bool, user_id):
    status = "accepted" if accept else "rejected"
    run("UPDATE connections SET status=%s WHERE id=%s", (status, conn_id))
    if accept:
        row = run("SELECT * FROM connections WHERE id=%s", (conn_id,), fetch="one")
        other = row["user_a"] if row["user_b"] == user_id else row["user_b"]
        log_activity(other, "Your connection request was accepted! 🤝")
        log_activity(user_id, "You accepted a connection! 🤝")

def get_connections(user_id):
    return run("""
        SELECT
            c.id              AS conn_id,
            c.user_a, c.user_b,
            u.id              AS partner_id,
            u.username,
            u.bio,
            u.credits         AS partner_credits
        FROM connections c
        JOIN users u
          ON u.id = CASE WHEN c.user_a=%s THEN c.user_b ELSE c.user_a END
        WHERE (c.user_a=%s OR c.user_b=%s)
          AND c.status = 'accepted'
        ORDER BY u.username
    """, (user_id, user_id, user_id), fetch="all")

def get_pending_requests(user_id):
    return run("""
        SELECT c.id AS conn_id, u.username, u.bio
        FROM connections c
        JOIN users u ON u.id = c.user_a
        WHERE c.user_b=%s AND c.status='pending'
    """, (user_id,), fetch="all")

def connection_between(user_id, other_id):
    return run(
        "SELECT * FROM connections WHERE ((user_a=%s AND user_b=%s) OR (user_a=%s AND user_b=%s)) AND status='accepted'",
        (user_id, other_id, other_id, user_id),
        fetch="one"
    )

# ─────────────────────────────────────────────
#  TASK / CREDIT HELPERS
# ─────────────────────────────────────────────
def create_task(from_id, to_id, conn_id, title, desc, credits_amt):
    me = get_user(from_id)
    if me["credits"] < credits_amt:
        return False, "You don't have enough credits!"
    if credits_amt <= 0:
        return False, "Credits must be positive."
    # Deduct (escrow) + insert task atomically
    conn = get_conn()
    with conn.cursor() as cur:
        cur.execute("UPDATE users SET credits = credits - %s WHERE id = %s", (credits_amt, from_id))
        cur.execute(
            """INSERT INTO tasks (from_user, to_user, conn_id, title, description, credits, status)
               VALUES (%s, %s, %s, %s, %s, %s, 'open')""",
            (from_id, to_id, conn_id, title, desc, credits_amt)
        )
    conn.commit()
    log_activity(to_id, f"New task request: '{title}' worth {credits_amt} credits! 🎯")
    return True, f"Task sent! {credits_amt} credits held in escrow."

def respond_task(task_id, action, responder_id):
    task = run("SELECT * FROM tasks WHERE id=%s", (task_id,), fetch="one")
    if not task:
        return False, "Task not found."

    conn = get_conn()
    with conn.cursor() as cur:
        if action == "reject" and task["status"] == "open":
            cur.execute("UPDATE users SET credits = credits + %s WHERE id = %s",
                        (task["credits"], task["from_user"]))
            cur.execute("UPDATE tasks SET status='rejected' WHERE id=%s", (task_id,))
            conn.commit()
            log_activity(task["from_user"],
                         f"Your task '{task['title']}' was rejected. Credits refunded. 💸")

        elif action == "accept" and task["status"] == "open":
            cur.execute("UPDATE tasks SET status='accepted' WHERE id=%s", (task_id,))
            conn.commit()
            log_activity(task["from_user"], f"Your task '{task['title']}' was accepted! ✅")

        elif action == "complete" and task["status"] == "accepted":
            cur.execute("UPDATE users SET credits = credits + %s WHERE id = %s",
                        (task["credits"], task["to_user"]))
            cur.execute(
                "UPDATE tasks SET status='completed', completed=NOW() WHERE id=%s",
                (task_id,)
            )
            conn.commit()
            log_activity(task["to_user"],
                         f"You earned {task['credits']} credits for '{task['title']}'! 💰")
            log_activity(task["from_user"], f"Task '{task['title']}' marked done! 🎉")

    return True, "Done!"

def get_tasks_for_user(user_id):
    sent = run("""
        SELECT t.*, u.username AS partner_name
        FROM tasks t
        JOIN users u ON u.id = t.to_user
        WHERE t.from_user = %s
        ORDER BY t.created DESC
    """, (user_id,), fetch="all")

    received = run("""
        SELECT t.*, u.username AS partner_name
        FROM tasks t
        JOIN users u ON u.id = t.from_user
        WHERE t.to_user = %s
        ORDER BY t.created DESC
    """, (user_id,), fetch="all")

    return sent or [], received or []

def log_activity(user_id, msg):
    run("INSERT INTO activity (user_id, msg) VALUES (%s, %s)", (user_id, msg))

def get_activity(user_id, limit=20):
    return run(
        "SELECT msg, ts FROM activity WHERE user_id=%s ORDER BY ts DESC LIMIT %s",
        (user_id, limit),
        fetch="all"
    ) or []

# ─────────────────────────────────────────────
#  UI HELPERS
# ─────────────────────────────────────────────
STATUS_COLOR = {
    "open":      "#f0a500",
    "accepted":  "#4CAF50",
    "completed": "#2196F3",
    "rejected":  "#e74c3c",
    "pending":   "#9b59b6",
}

def status_badge(s):
    color = STATUS_COLOR.get(s, "#888")
    return (f'<span style="background:{color};color:#fff;'
            f'padding:2px 10px;border-radius:12px;font-size:0.8em">{s.upper()}</span>')

def credit_chip(n, label=""):
    return (f'<span style="background:#1a1a2e;color:#f0a500;'
            f'padding:3px 12px;border-radius:20px;font-weight:bold">💰 {n} {label}</span>')

# ─────────────────────────────────────────────
#  PAGE: AUTH
# ─────────────────────────────────────────────
def page_auth():
    st.markdown("""
    <div style="text-align:center;padding:2rem 0 1rem">
        <h1 style="font-size:3rem;margin:0">💳 CreditFriends</h1>
        <p style="color:#aaa;font-size:1.1rem">Spend credits, make memories.</p>
    </div>
    """, unsafe_allow_html=True)

    tab_login, tab_reg = st.tabs(["🔑 Login", "✨ Register"])

    with tab_login:
        with st.form("login_form"):
            u = st.text_input("Username")
            p = st.text_input("Password", type="password")
            if st.form_submit_button("Login", use_container_width=True):
                user = login_user(u, p)
                if user:
                    st.session_state.user = dict(user)
                    st.rerun()
                else:
                    st.error("Invalid credentials.")

    with tab_reg:
        with st.form("reg_form"):
            u = st.text_input("Choose a username")
            p = st.text_input("Password", type="password")
            p2 = st.text_input("Confirm Password", type="password")
            bio = st.text_area("Bio (optional)", placeholder="Tell friends a bit about you…")
            if st.form_submit_button("Create Account", use_container_width=True):
                if p != p2:
                    st.error("Passwords don't match.")
                elif len(u) < 3:
                    st.error("Username must be at least 3 characters.")
                elif len(p) < 4:
                    st.error("Password must be at least 4 characters.")
                else:
                    ok, msg = register_user(u, p, bio)
                    if ok:
                        st.success(msg)
                    else:
                        st.error(msg)

# ─────────────────────────────────────────────
#  PAGE: MAIN APP
# ─────────────────────────────────────────────
def page_app():
    user = st.session_state.user
    fresh = get_user(user["id"])
    st.session_state.user = fresh
    user = fresh

    with st.sidebar:
        st.markdown(f"### 👋 {user['username']}")
        st.markdown(credit_chip(user['credits'], "credits"), unsafe_allow_html=True)
        if user.get("bio"):
            st.caption(user["bio"])
        st.divider()

        nav = st.radio(
            "Navigate",
            ["🏠 Home", "👥 Connections", "📋 Tasks", "🔔 Activity", "⚙️ Profile"],
            label_visibility="collapsed"
        )
        st.divider()
        if st.button("🚪 Logout", use_container_width=True):
            st.session_state.user = None
            st.rerun()

    if nav == "🏠 Home":
        page_home(user)
    elif nav == "👥 Connections":
        page_connections(user)
    elif nav == "📋 Tasks":
        page_tasks(user)
    elif nav == "🔔 Activity":
        page_activity(user)
    elif nav == "⚙️ Profile":
        page_profile(user)

# ─────────────────────────────────────────────
#  PAGE: HOME
# ─────────────────────────────────────────────
def page_home(user):
    st.title("🏠 Home")

    pending = get_pending_requests(user["id"])
    if pending:
        st.info(f"📬 You have **{len(pending)}** pending connection request(s). Check **Connections** tab!")

    st.subheader("🔍 Find Friends")
    query = st.text_input("Search by username", placeholder="Start typing…")

    if query:
        results = search_users(query, user["id"])
        if results:
            for r in results:
                with st.container(border=True):
                    col1, col2, col3 = st.columns([3, 2, 2])
                    with col1:
                        st.markdown(f"**{r['username']}**")
                        st.caption(r["bio"] or "No bio yet.")
                    with col2:
                        existing = run(
                            "SELECT status FROM connections WHERE (user_a=%s AND user_b=%s) OR (user_a=%s AND user_b=%s)",
                            (user["id"], r["id"], r["id"], user["id"]),
                            fetch="one"
                        )
                        if existing:
                            st.markdown(status_badge(existing["status"]), unsafe_allow_html=True)
                    with col3:
                        if not existing:
                            if st.button("➕ Connect", key=f"conn_{r['id']}"):
                                ok, msg = send_connection(user["id"], r["id"])
                                st.toast(msg)
                                st.rerun()
                        elif existing["status"] == "accepted":
                            st.success("Connected ✓")
        else:
            st.warning("No users found.")
    else:
        st.markdown("""
        <div style="text-align:center;padding:3rem;color:#888">
            <div style="font-size:4rem">🔎</div>
            <p>Search for friends by username to connect with them.</p>
        </div>
        """, unsafe_allow_html=True)

    conns = get_connections(user["id"])
    if conns:
        st.divider()
        st.subheader(f"🤝 Your Network ({len(conns)} friends)")
        cols = st.columns(min(len(conns), 3))
        for i, c in enumerate(conns[:6]):
            with cols[i % 3]:
                with st.container(border=True):
                    st.markdown(f"**{c['username']}**")
                    st.markdown(credit_chip(c["partner_credits"]), unsafe_allow_html=True)
                    st.caption(c["bio"] or "")

# ─────────────────────────────────────────────
#  PAGE: CONNECTIONS
# ─────────────────────────────────────────────
def page_connections(user):
    st.title("👥 Connections")

    pending = get_pending_requests(user["id"])
    if pending:
        st.subheader(f"📬 Pending Requests ({len(pending)})")
        for req in pending:
            with st.container(border=True):
                col1, col2, col3 = st.columns([3, 1, 1])
                col1.markdown(f"**{req['username']}** wants to connect")
                col1.caption(req["bio"] or "")
                if col2.button("✅ Accept", key=f"acc_{req['conn_id']}"):
                    respond_connection(req["conn_id"], True, user["id"])
                    st.toast(f"Connected with {req['username']}!")
                    st.rerun()
                if col3.button("❌ Reject", key=f"rej_{req['conn_id']}"):
                    respond_connection(req["conn_id"], False, user["id"])
                    st.rerun()
        st.divider()

    conns = get_connections(user["id"])
    if conns:
        st.subheader("💼 Your Connection Wallets")
        for c in conns:
            with st.expander(f"🤝 {c['username']}", expanded=False):
                col1, col2 = st.columns(2)
                with col1:
                    st.markdown("**Your Credits**")
                    st.markdown(credit_chip(user["credits"]), unsafe_allow_html=True)
                with col2:
                    st.markdown(f"**{c['username']}'s Credits**")
                    st.markdown(credit_chip(c["partner_credits"]), unsafe_allow_html=True)

                st.markdown("---")
                st.markdown("**🎯 Send a Task / Dare**")
                with st.form(f"task_form_{c['conn_id']}"):
                    title = st.text_input("Task title", placeholder="e.g. Buy me a coffee ☕")
                    desc  = st.text_area("Description (optional)", placeholder="Details, rules…")
                    max_cr = max(1, user["credits"])
                    amt = st.number_input(
                        "Credits to offer", min_value=1, max_value=max_cr,
                        value=min(10, max_cr)
                    )
                    if st.form_submit_button("💸 Send Task", use_container_width=True):
                        ok, msg = create_task(
                            user["id"], c["partner_id"], c["conn_id"],
                            title, desc, amt
                        )
                        if ok:
                            st.success(msg)
                            st.rerun()
                        else:
                            st.error(msg)
    else:
        st.markdown("""
        <div style="text-align:center;padding:3rem;color:#888">
            <div style="font-size:4rem">🤷</div>
            <p>No connections yet. Search for friends on the Home page!</p>
        </div>
        """, unsafe_allow_html=True)

# ─────────────────────────────────────────────
#  PAGE: TASKS
# ─────────────────────────────────────────────
def page_tasks(user):
    st.title("📋 Tasks")
    sent, received = get_tasks_for_user(user["id"])

    tab1, tab2 = st.tabs([f"📤 Sent ({len(sent)})", f"📥 Received ({len(received)})"])

    with tab1:
        if sent:
            for t in sent:
                with st.container(border=True):
                    col1, col2 = st.columns([3, 1])
                    with col1:
                        st.markdown(f"**{t['title']}** → `{t['partner_name']}`")
                        if t["description"]:
                            st.caption(t["description"])
                        st.markdown(
                            credit_chip(t["credits"]) + "  " + status_badge(t["status"]),
                            unsafe_allow_html=True
                        )
                        st.caption(f"Sent: {str(t['created'])[:16]}")
                    with col2:
                        if t["status"] == "accepted":
                            if st.button("✅ Mark Done", key=f"done_{t['id']}",
                                         help="Confirm task completed & release credits"):
                                respond_task(t["id"], "complete", user["id"])
                                st.toast("Credits released! 💸")
                                st.rerun()
        else:
            st.info("You haven't sent any tasks yet.")

    with tab2:
        if received:
            for t in received:
                with st.container(border=True):
                    col1, col2 = st.columns([3, 1])
                    with col1:
                        st.markdown(f"**{t['title']}** ← `{t['partner_name']}`")
                        if t["description"]:
                            st.caption(t["description"])
                        st.markdown(
                            credit_chip(t["credits"]) + "  " + status_badge(t["status"]),
                            unsafe_allow_html=True
                        )
                        st.caption(f"Received: {str(t['created'])[:16]}")
                    with col2:
                        if t["status"] == "open":
                            if st.button("✅ Accept", key=f"tacc_{t['id']}"):
                                respond_task(t["id"], "accept", user["id"])
                                st.rerun()
                            if st.button("❌ Reject", key=f"trej_{t['id']}"):
                                respond_task(t["id"], "reject", user["id"])
                                st.rerun()
                        elif t["status"] == "accepted":
                            st.markdown(status_badge("accepted"), unsafe_allow_html=True)
                            st.caption("Waiting for sender to confirm…")
        else:
            st.info("No tasks assigned to you yet.")

# ─────────────────────────────────────────────
#  PAGE: ACTIVITY
# ─────────────────────────────────────────────
def page_activity(user):
    st.title("🔔 Activity")
    activities = get_activity(user["id"])
    if activities:
        for a in activities:
            with st.container(border=True):
                st.markdown(a["msg"])
                st.caption(str(a["ts"])[:16])
    else:
        st.info("No activity yet. Connect with friends and start sending tasks!")

# ─────────────────────────────────────────────
#  PAGE: PROFILE
# ─────────────────────────────────────────────
def page_profile(user):
    st.title("⚙️ My Profile")

    with st.container(border=True):
        col1, col2 = st.columns([1, 2])
        with col1:
            st.markdown(f"## {user['username'][0].upper()}")
        with col2:
            st.markdown(f"**@{user['username']}**")
            st.markdown(credit_chip(user["credits"], "credits"), unsafe_allow_html=True)
            st.caption(f"Member since: {str(user.get('created',''))[:10]}")

    st.subheader("Edit Bio")
    with st.form("bio_form"):
        new_bio = st.text_area("Bio", value=user.get("bio", ""),
                               placeholder="Tell friends about yourself…")
        if st.form_submit_button("Save"):
            update_bio(user["id"], new_bio)
            st.session_state.user["bio"] = new_bio
            st.success("Bio updated!")

    st.divider()
    st.subheader("📊 Stats")
    sent, received = get_tasks_for_user(user["id"])
    conns = get_connections(user["id"])
    done = [t for t in received if t["status"] == "completed"]
    earned = sum(t["credits"] for t in done)

    c1, c2, c3 = st.columns(3)
    c1.metric("Friends", len(conns))
    c2.metric("Tasks Sent", len(sent))
    c3.metric("Tasks Received", len(received))
    c1.metric("Tasks Completed", len(done))
    c2.metric("Credits Earned", earned)
    c3.metric("Credits Balance", user["credits"])

# ─────────────────────────────────────────────
#  MAIN
# ─────────────────────────────────────────────
def main():
    st.set_page_config(
        page_title="CreditFriends",
        page_icon="💳",
        layout="wide",
        initial_sidebar_state="expanded"
    )

    st.markdown("""
    <style>
        .stApp { background: linear-gradient(135deg,#0f0f1a 0%,#1a1a2e 100%); }
        section[data-testid="stSidebar"] { background: #12122a; }
        .stButton > button { border-radius: 20px; font-weight: 600; }
        div[data-testid="stMetricValue"] { font-size: 2rem; color: #f0a500; }
        .stTabs [data-baseweb="tab"] { font-weight: 600; }
        div[data-testid="stExpander"] { border: 1px solid #2a2a4a; border-radius: 10px; }
    </style>
    """, unsafe_allow_html=True)

    if "user" not in st.session_state:
        st.session_state.user = None

    if st.session_state.user is None:
        page_auth()
    else:
        page_app()

if __name__ == "__main__":
    main()
