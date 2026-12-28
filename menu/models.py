from django.db import models

from business.models import Branch


class Category(models.Model):
    name = models.CharField(max_length=60, unique=True)
    position = models.PositiveSmallIntegerField(default=0)

    class Meta:
        verbose_name_plural = "categories"
        ordering = ["position", "name"]

    def __str__(self):
        return self.name


class MenuItem(models.Model):
    class Picture(models.TextChoices):
        """The drawing on the till button. The till holds the colours."""

        TOMATO_RICE = "tomato_rice"
        WAAKYE = "waakye"
        WHITE_RICE = "white_rice"
        GRILLED_FISH = "grilled_fish"
        SOUP = "soup"
        PLANTAIN = "plantain"
        SALAD = "salad"
        RED_DRINK = "red_drink"
        WATER = "water"
        DARK_DRINK = "dark_drink"

    category = models.ForeignKey(Category, on_delete=models.PROTECT, related_name="items")
    name = models.CharField(max_length=80)
    price = models.PositiveIntegerField("price (pesewas)")
    picture = models.CharField(
        max_length=20,
        choices=Picture,
        blank=True,
        help_text="Empty: a plain plate. Cooks go by the picture, so choose one only if it fits.",
    )
    sold_out_at = models.ManyToManyField(Branch, blank=True, related_name="sold_out_items")
    position = models.PositiveSmallIntegerField(default=0)
    is_active = models.BooleanField(default=True, help_text="Off: taken off the menu.")

    class Meta:
        ordering = ["position", "name"]

    def __str__(self):
        return self.name


class Option(models.Model):
    """A choice made when ordering, such as the chicken in "Jollof rice with chicken"."""

    item = models.ForeignKey(MenuItem, on_delete=models.CASCADE, related_name="options")
    name = models.CharField(max_length=60)
    extra = models.PositiveIntegerField("extra price (pesewas)", default=0)
    position = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["position", "id"]

    def __str__(self):
        return self.name
