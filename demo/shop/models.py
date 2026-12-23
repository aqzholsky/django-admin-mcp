from django.conf import settings
from django.db import models


class Order(models.Model):
    title = models.CharField(max_length=50)
    secret = models.CharField(max_length=50, default="TOPSECRET")
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)


class Payment(models.Model):
    amount = models.IntegerField()
