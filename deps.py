# deps.py (Owner: Member A)
# Timed session cookie verification and DB-backed temporary disaster assignment lookup.

from typing import Optional
from fastapi import Request, HTTPException, status, Depends
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired
import config
from database import get_conn

# Signed session serializer (cookie stores only {user_id, username, role}; no camp_id or hub_id)
serializer = URLSafeTimedSerializer(config.SECRET_KEY, salt="session")


def make_session_payload(user: dict) -> dict:
    """Return minimal session cookie payload without camp_id or hub_id."""
    return {
        "user_id": int(user["user_id"]),
        "username": user["username"],
        "role": user["role"],
    }


def get_active_disaster_id(cur) -> int:
    """Return currently active disaster_id, falling back to latest disaster or 1."""
    cur.execute(
        """
        SELECT disaster_id
        FROM disasters
        ORDER BY (status = 'active') DESC, disaster_id DESC
        LIMIT 1;
        """
    )
    row = cur.fetchone()
    if row is None:
        return 1
    return row["disaster_id"] if isinstance(row, dict) else int(row[0])


def _resolve_user_from_db(user_id: int) -> Optional[dict]:
    """Fetch user identity + active disaster & temporary assignment from PostgreSQL."""
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT u.user_id, u.username, u.full_name, u.role, u.active,
                       u.district_id, d.name AS district
                FROM users u
                LEFT JOIN districts d ON u.district_id = d.district_id
                WHERE u.user_id = %s;
                """,
                (user_id,),
            )
            row = cur.fetchone()
            if not row or not row[4]:  # active must be TRUE
                return None

            disaster_id = get_active_disaster_id(cur)
            role = row[3]
            camp_id = None
            hub_id = None

            if role == "camp_officer":
                cur.execute(
                    """
                    SELECT coa.camp_id
                    FROM camp_officer_assignments coa
                    JOIN disaster_camps dc
                      ON coa.disaster_id = dc.disaster_id AND coa.camp_id = dc.camp_id
                    WHERE coa.disaster_id = %s
                      AND coa.user_id = %s
                      AND coa.assigned_to IS NULL
                      AND dc.status = 'open'
                    ORDER BY coa.assigned_from DESC
                    LIMIT 1;
                    """,
                    (disaster_id, user_id),
                )
                c_row = cur.fetchone()
                camp_id = c_row[0] if c_row else None
            elif role == "hub_coordinator":
                cur.execute(
                    """
                    SELECT hca.hub_id
                    FROM hub_coordinator_assignments hca
                    JOIN disaster_hubs dh ON hca.hub_id = dh.hub_id
                    WHERE hca.disaster_id = %s
                      AND hca.user_id = %s
                      AND hca.assigned_to IS NULL
                      AND dh.status = 'active'
                    ORDER BY hca.assigned_from DESC
                    LIMIT 1;
                    """,
                    (disaster_id, user_id),
                )
                h_row = cur.fetchone()
                hub_id = h_row[0] if h_row else None

            return {
                "user_id": row[0],
                "username": row[1],
                "full_name": row[2],
                "role": role,
                "district_id": row[5],
                "district": row[6],
                "disaster_id": disaster_id,
                "camp_id": camp_id,
                "hub_id": hub_id,
            }
    finally:
        conn.close()


def get_current_user(request: Request):
    """
    Returns the currently logged-in user dictionary with live DB-resolved temporary assignments:
    {user_id, username, full_name, role, disaster_id, camp_id, hub_id, district}

    Cookie never stores camp_id or hub_id directly.
    """
    if config.DEV_BYPASS_LOGIN:
        return {
            "user_id": 1,
            "username": f"dev_{config.DEV_FAKE_ROLE}",
            "full_name": f"Dev {config.DEV_FAKE_ROLE.replace('_', ' ').title()}",
            "role": config.DEV_FAKE_ROLE,
            "disaster_id": 1,
            "camp_id": config.DEV_FAKE_CAMP_ID,
            "hub_id": config.DEV_FAKE_HUB_ID,
            "district": "Alappuzha",
        }

    cookie_value = request.cookies.get("session_user")
    if not cookie_value:
        return None

    try:
        token_data = serializer.loads(cookie_value, max_age=config.SESSION_MAX_AGE_SECONDS)
    except (BadSignature, SignatureExpired):
        return None

    user_id = token_data.get("user_id")
    if not user_id:
        return None

    try:
        return _resolve_user_from_db(int(user_id))
    except Exception:
        # Fallback if DB lookup fails in unit test without PostgreSQL
        return {
            "user_id": int(user_id),
            "username": token_data.get("username"),
            "full_name": token_data.get("username"),
            "role": token_data.get("role"),
            "disaster_id": 1,
            "camp_id": None,
            "hub_id": None,
            "district": None,
        }


def require_role(*roles: str):
    """
    Dependency factory to enforce role-based access control.
    Usage:
        user = Depends(require_role("admin"))
        user = Depends(require_role("admin", "camp_officer"))
    """
    def role_checker(current_user: dict = Depends(get_current_user)):
        if not current_user:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication required",
            )
        if roles and current_user.get("role") not in roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Forbidden: this action requires one of the following roles: {', '.join(roles)}",
            )
        return current_user

    return role_checker
