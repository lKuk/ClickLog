from .permissions import is_admin, visible_journals


def navigation(request):
    if not request.user.is_authenticated:
        return {}
    return {
        'nav_journals': visible_journals(request.user).only('id', 'name'),
        'user_is_admin': is_admin(request.user),
    }
