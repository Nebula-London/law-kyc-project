from django import template
from django.conf import settings
from django.utils import timezone
from django.utils.safestring import mark_safe

register = template.Library()


@register.simple_tag(takes_context=True)
def current(context, *names):
    match = context["request"].resolver_match
    return mark_safe('aria-current="page"') if match and match.url_name in names else ""


@register.simple_tag
def nav_counts():
    from datetime import timedelta

    from documents.models import Submission
    from intake.models import Questionnaire
    from practice.models import Communication, Deadline, FileReview, PostItem

    counts = {
        "review": Submission.objects.filter(
            decision="waiting", document__is_withdrawn=False, document__matter__status="open").count()
        + Questionnaire.objects.filter(status="submitted").exclude(matter__status="closed").count()
    }
    today = timezone.localdate()
    if 3 in settings.OPTIONAL_MODULES:
        counts["compliance"] = (
            Deadline.objects.filter(done_at=None, date__lte=today + timedelta(days=7)).exclude(matter__status="closed").count()
            + FileReview.objects.filter(completed_at=None, due_on__lt=today).exclude(matter__status="closed").count()
            + PostItem.objects.filter(posted_at=None).count()
        )
    if 4 in settings.OPTIONAL_MODULES:
        counts["unfiled"] = Communication.objects.filter(matter=None, is_ignored=False).count()
    return counts
