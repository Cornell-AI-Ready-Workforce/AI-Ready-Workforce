"""Typed look fields within the extensible session policy response."""

from typing_extensions import TypedDict

from pydantic import ConfigDict

from app.schemas.document_look import DocumentLook


class CoworkBriefPayload(TypedDict, total=False):
    __pydantic_config__ = ConfigDict(extra="allow")

    look: DocumentLook


class SessionReadPolicy(TypedDict, total=False):
    __pydantic_config__ = ConfigDict(extra="allow")

    cowork_brief: CoworkBriefPayload
