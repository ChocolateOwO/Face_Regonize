"""Sign-in attempt limit: blocks repeated guesses, per address and username."""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi import HTTPException, Request, Response
from sqlmodel import Session, SQLModel, create_engine

from app.api import auth
from app.auth.security import hash_password
from app.models.models import User


class LoginLimitTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")
        self.addCleanup(self.engine.dispose)
        SQLModel.metadata.create_all(self.engine)
        with Session(self.engine) as session:
            session.add(User(username="limit-user", password_hash=hash_password("right")))
            session.commit()
        p = patch.object(auth, "LOGIN_ATTEMPTS", 3)  # password hashing is slow on purpose
        p.start()
        self.addCleanup(p.stop)
        auth._attempts.clear()
        self.addCleanup(auth._attempts.clear)

    def login(self, password, username="limit-user", host="10.0.0.1"):
        """(status, headers) of one sign-in from the given address."""
        request = Request({"type": "http", "scheme": "http", "path": "/", "headers": [],
                           "server": ("testserver", 80), "client": (host, 50000)})
        body = auth.LoginRequest(username=username, password=password)
        with Session(self.engine) as session:
            try:
                auth.login(body, request, Response(), session)
            except HTTPException as exc:
                return exc.status_code, exc.headers
        return 200, None

    def fail_until_blocked(self):
        for _ in range(auth.LOGIN_ATTEMPTS):
            self.assertEqual(self.login("wrong")[0], 401)

    def test_blocks_even_the_right_password_until_the_window_passes(self):
        self.fail_until_blocked()
        status, headers = self.login("right")
        self.assertEqual(status, 429)
        self.assertGreater(int(headers["Retry-After"]), 0)
        later = auth.time.monotonic() + auth.LOGIN_WINDOW_SECONDS
        with patch.object(auth.time, "monotonic", return_value=later):
            self.assertEqual(self.login("right")[0], 200)

    def test_other_address_and_other_username_are_not_blocked(self):
        self.fail_until_blocked()
        self.assertEqual(self.login("right", host="10.0.0.2")[0], 200)
        self.assertEqual(self.login("wrong", username="someone")[0], 401)

    def test_success_clears_the_count(self):
        for _ in range(auth.LOGIN_ATTEMPTS - 1):
            self.login("wrong")
        self.assertEqual(self.login("right")[0], 200)
        self.fail_until_blocked()

    def test_made_up_usernames_do_not_fill_the_memory(self):
        with patch.object(auth, "MAX_TRACKED", 3):
            for i in range(6):
                self.login("wrong", username=f"nobody-{i}")
        self.assertEqual([name for _host, name in auth._attempts], ["nobody-3", "nobody-4", "nobody-5"])


if __name__ == "__main__":
    unittest.main()
