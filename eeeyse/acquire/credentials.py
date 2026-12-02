"""采集凭据仅保存在系统密钥库，与模型 key 分账户。"""
import keyring
from keyring.errors import KeyringError, PasswordDeleteError

SERVICE = "eeeyse"
ACCOUNT = "source:github"


class CredentialError(ValueError):
    pass


def get_token() -> str | None:
    try:
        return keyring.get_password(SERVICE, ACCOUNT)
    except KeyringError:
        raise CredentialError("无法访问系统密钥库，请检查钥匙串或凭据管理器") from None


def status() -> dict:
    try:
        key = get_token()
        return {"configured": bool(key), "hint": "…" + key[-4:] if key else "", "error": None}
    except CredentialError as exc:
        return {"configured": False, "hint": "", "error": str(exc)}


def set_token(value: str) -> dict:
    value = value.strip()
    if len(value) < 16 or len(value) > 512 or any(c.isspace() for c in value) or not value.isascii():
        raise CredentialError("GitHub token 格式无效，请粘贴完整 token")
    try:
        keyring.set_password(SERVICE, ACCOUNT, value)
    except KeyringError:
        raise CredentialError("无法保存到系统密钥库") from None
    return status()


def delete_token() -> dict:
    try:
        keyring.delete_password(SERVICE, ACCOUNT)
    except PasswordDeleteError:
        pass
    except KeyringError:
        raise CredentialError("无法从系统密钥库删除 token") from None
    return status()
