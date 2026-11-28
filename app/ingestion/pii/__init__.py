"""Seudonimización, generalización y derecho al olvido de la ingesta."""

from app.ingestion.pii.forget import ForgetError, ForgetReport, forget_subject
from app.ingestion.pii.generalize import generalize_profile
from app.ingestion.pii.hashing import opaque_id, value_hmac
from app.ingestion.pii.pseudonymizer import Pseudonymizer, PseudonymResult

__all__ = [
    "ForgetError",
    "ForgetReport",
    "PseudonymResult",
    "Pseudonymizer",
    "forget_subject",
    "generalize_profile",
    "opaque_id",
    "value_hmac",
]
