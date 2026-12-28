from django.db.models import Prefetch

from .models import Category, Extra, MenuItem


def menu_json(branch):
    items = MenuItem.objects.filter(is_active=True).prefetch_related(
        "options", Prefetch("extras", Extra.objects.filter(is_active=True))
    )
    sold_out = set(branch.sold_out_items.values_list("pk", flat=True))
    return [
        {
            "id": category.pk,
            "name": category.name,
            "items": [
                {
                    "id": item.pk,
                    "name": item.name,
                    "price": item.price,
                    "picture": item.picture,
                    "soldOut": item.pk in sold_out,
                    "options": [
                        {"id": option.pk, "name": option.name, "extra": option.extra}
                        for option in item.options.all()
                    ],
                    "extras": [
                        {"id": extra.pk, "name": extra.name, "price": extra.price}
                        for extra in item.extras.all()
                    ],
                }
                for item in category.items.all()
            ],
        }
        for category in Category.objects.prefetch_related(Prefetch("items", items))
        if category.items.all()
    ]
