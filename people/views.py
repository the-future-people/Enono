from rest_framework import serializers, status
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from .auth import check_sign_in
from .models import DeviceSession


class SignInInput(serializers.Serializer):
    username = serializers.CharField(max_length=150)
    password = serializers.CharField(max_length=128, trim_whitespace=False)


def user_json(user):
    return {
        "id": user.pk,
        "username": user.username,
        "name": user.display_name,
        "role": user.role,
    }


@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
def sign_in(request):
    data = SignInInput(data=request.data)
    data.is_valid(raise_exception=True)
    user = check_sign_in(request, **data.validated_data)
    return Response({"token": DeviceSession.start(user), "user": user_json(user)})


@api_view(["POST"])
def sign_out(request):
    request.auth.delete()
    return Response(status=status.HTTP_204_NO_CONTENT)
