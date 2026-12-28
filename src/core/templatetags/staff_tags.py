from django import template
from django.conf import settings
from django.utils import timezone
from django.utils.safestring import mark_safe

register = template.Library()


@register.simple_tag(takes_context=True)
def current(context, *names):
    match = context["request"].resolver_match
    return mark_safe('aria-current="page"') if match and match.url_name in names else ""


@register.simple_tag(takes_context=True)
def nav_counts(context):
    from datetime import timedelta

    from documents.models import Submission
    from intake.models import Questionnaire
    from practice.models import Deadline, FileReview, PostItem
    from practice.services import unfiled_for
    from staff.access import own

    request = context["request"]
    waiting = Submission.objects.filter(decision="waiting", document__is_withdrawn=False, document__matter__status="open")
    counts = {
        "review": own(request, waiting, "document__matter").count()
        + own(request, Questionnaire.objects.filter(status="submitted")).exclude(matter__status="closed").count()
    }
    today = timezone.localdate()
    if 3 in settings.OPTIONAL_MODULES:
        counts["compliance"] = (
            own(request, Deadline.objects.filter(done_at=None, date__lte=today + timedelta(days=7))).exclude(matter__status="closed").count()
            + own(request, FileReview.objects.filter(completed_at=None, due_on__lt=today)).exclude(matter__status="closed").count()
            + own(request, PostItem.objects.filter(posted_at=None)).count()
        )
    if 4 in settings.OPTIONAL_MODULES:
        counts["unfiled"] = unfiled_for(request.user).count()
    return counts
