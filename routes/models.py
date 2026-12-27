from django.db import models


class LocationSource(models.TextChoices):
    CENSUS_PLACE = "census_place", "Census place interior point"
    POSTAL_CITY = "postal_city", "Median of the city's ZIP code points"


class City(models.Model):
    state = models.CharField(max_length=2)
    key = models.CharField(max_length=100)
    name = models.CharField(max_length=100)
    latitude = models.FloatField()
    longitude = models.FloatField()
    source = models.CharField(max_length=20, choices=LocationSource)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["state", "key"], name="unique_city_per_state")
        ]

    def __str__(self) -> str:
        return f"{self.name}, {self.state}"


class FuelStation(models.Model):
    opis_id = models.PositiveIntegerField(primary_key=True)
    name = models.CharField(max_length=200)
    address = models.CharField(max_length=200)
    city = models.CharField(max_length=100)
    state = models.CharField(max_length=2)
    price = models.DecimalField(max_digits=8, decimal_places=5)
    latitude = models.FloatField(null=True)
    longitude = models.FloatField(null=True)
    location_source = models.CharField(max_length=20, choices=LocationSource, blank=True)
    updated_at = models.DateTimeField(db_index=True)

    def __str__(self) -> str:
        return f"{self.name} ({self.city}, {self.state})"
