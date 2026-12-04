from django.apps import AppConfig


class PointOfSaleConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'apps.point_of_sale'
    label = 'point_of_sale'
    verbose_name = 'Point of Sale'
