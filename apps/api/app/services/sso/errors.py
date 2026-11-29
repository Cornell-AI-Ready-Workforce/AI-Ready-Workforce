"""The SSO refusal type and the inactive-member refusal, shared by the handshake and provisioning."""


class SSOError(Exception):
    """Raised on any failure in the OIDC handshake."""


INACTIVE_MEMBER_ERROR = "user is not an active member of this tenant"
