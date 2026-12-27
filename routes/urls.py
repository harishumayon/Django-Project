from django.urls import path

from routes.views import OptimizeRouteView, route_map

urlpatterns = [
    path("api/v1/routes/optimize/", OptimizeRouteView.as_view(), name="optimize-route"),
    path("routes/<slug:plan_id>/map/", route_map, name="route-map"),
]
