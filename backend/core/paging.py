"""Page the staff lists. Each list on a screen uses its own query parameter."""
from django.core.paginator import Paginator

PAGE_SIZES = (5, 10, 25, 50)


def page_size(request, default=10):
    try:
        size = int(request.GET.get('per') or default)
    except (TypeError, ValueError):
        size = default
    if size in PAGE_SIZES:
        return size
    return default if default in PAGE_SIZES else 10


def paginate(request, queryset, param='page', *, default_per=10):
    paginator = Paginator(queryset, page_size(request, default=default_per))
    page = paginator.get_page(request.GET.get(param) or 1)
    query = request.GET.copy()
    query.pop(param, None)
    page.param = param
    page.base_query = query.urlencode()
    return page
