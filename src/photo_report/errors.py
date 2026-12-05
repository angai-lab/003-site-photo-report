"""利用者に見せるエラー。message は画面にそのまま出すので、何が・どう直せばよいかを日本語で書く。"""
from __future__ import annotations


class AppError(Exception):
    status = 400

    def __init__(self, message: str, *, code: str = "invalid"):
        super().__init__(message)
        self.message = message
        self.code = code


class NotFound(AppError):
    status = 404

    def __init__(self, message: str = "見つかりません。"):
        super().__init__(message, code="not_found")


class Conflict(AppError):
    status = 409

    def __init__(self, message: str, *, code: str = "conflict"):
        super().__init__(message, code=code)
