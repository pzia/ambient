"""Compatibility shim. New code should import sttloop.teacher_api."""
from .teacher_api import list_models, transcribe_teacher, TeacherQuotaExceeded, quota_usage

__all__ = ["list_models", "transcribe_teacher", "TeacherQuotaExceeded", "quota_usage"]
