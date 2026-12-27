from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render
from django.urls import reverse
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from routes.serializers import RouteRequestSerializer
from routes.services.planner import get_plan, plan_route


class OptimizeRouteView(APIView):
    def post(self, request: Request) -> Response:
        serializer = RouteRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        plan, external_calls = plan_route(
            serializer.validated_data["start_location"],
            serializer.validated_data["finish_location"],
        )
        map_path = reverse("route-map", args=[plan["id"]])
        return Response(
            {
                **plan,
                "map_url": request.build_absolute_uri(map_path),
                "external_api_calls": external_calls,
            }
        )


def route_map(request: HttpRequest, plan_id: str) -> HttpResponse:
    plan = get_plan(plan_id)
    if plan is None:
        raise Http404("This route plan does not exist or has expired.")
    return render(request, "routes/map.html", {"plan": plan})
