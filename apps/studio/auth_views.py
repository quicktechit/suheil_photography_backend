"""JWT authentication & profile APIs for cameramen (register, login, profile)."""
from django.contrib.auth import authenticate, get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from drf_spectacular.utils import extend_schema
from rest_framework import permissions, serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.tokens import RefreshToken

User = get_user_model()

DEFAULT_ADMIN_USERNAME = "khan"
RESERVED_PRIVILEGE_FIELDS = ("is_staff", "is_superuser", "is_admin")


class CameramanProfileSerializer(serializers.ModelSerializer):
    full_name = serializers.SerializerMethodField(read_only=True)

    class Meta:
        model = User
        fields = [
            "id",
            "username",
            "email",
            "first_name",
            "last_name",
            "full_name",
            "is_active",
            "is_staff",
            "date_joined",
        ]
        read_only_fields = ["id", "username", "is_active", "is_staff", "date_joined"]

    def get_full_name(self, obj) -> str:
        return obj.get_full_name().strip() or obj.username

    def validate_email(self, value: str) -> str:
        email = value.strip().lower()
        if not email:
            return ""
        qs = User.objects.filter(email__iexact=email)
        if self.instance is not None:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError("A user with this email already exists.")
        return email


class CameramanRegisterSerializer(serializers.Serializer):
    username = serializers.CharField(max_length=150)
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True, min_length=8, style={"input_type": "password"})
    first_name = serializers.CharField(max_length=150, required=False, allow_blank=True, default="")
    last_name = serializers.CharField(max_length=150, required=False, allow_blank=True, default="")

    def validate_username(self, value: str) -> str:
        username = value.strip()
        if username.lower() == DEFAULT_ADMIN_USERNAME:
            raise serializers.ValidationError("This username is reserved for the default admin account.")
        if User.objects.filter(username__iexact=username).exists():
            raise serializers.ValidationError("A user with this username already exists.")
        return username

    def validate_email(self, value: str) -> str:
        email = value.strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise serializers.ValidationError("A user with this email already exists.")
        return email

    def validate_password(self, value: str) -> str:
        try:
            validate_password(value)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(list(exc.messages))
        return value

    def create(self, validated_data):
        # Cameramen can never create admin/staff accounts through registration.
        return User.objects.create_user(
            username=validated_data["username"],
            email=validated_data["email"],
            password=validated_data["password"],
            first_name=validated_data.get("first_name", "").strip(),
            last_name=validated_data.get("last_name", "").strip(),
            is_active=True,
            is_staff=False,
            is_superuser=False,
        )


class CameramanLoginSerializer(serializers.Serializer):
    username = serializers.CharField(
        help_text="Username or email address (supports default admin 'khan' and registered cameramen).",
    )
    password = serializers.CharField(write_only=True, style={"input_type": "password"})


class CameramanAuthResponseSerializer(serializers.Serializer):
    access = serializers.CharField()
    refresh = serializers.CharField()
    user = CameramanProfileSerializer()


def _is_truthy(value) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("true", "1", "yes")


def _build_auth_payload(user) -> dict:
    refresh = RefreshToken.for_user(user)
    return {
        "access": str(refresh.access_token),
        "refresh": str(refresh),
        "user": CameramanProfileSerializer(user).data,
    }


class CameramanRegisterView(APIView):
    """
    Register a new non-admin cameraman account and return JWT access/refresh tokens + profile.
    Creating new admin accounts or using the reserved default admin username is forbidden.
    """
    permission_classes = [permissions.AllowAny]

    @extend_schema(
        request=CameramanRegisterSerializer,
        responses={201: CameramanAuthResponseSerializer},
    )
    def post(self, request):
        if any(_is_truthy(request.data.get(field)) for field in RESERVED_PRIVILEGE_FIELDS):
            return Response(
                {
                    "code": "admin_creation_forbidden",
                    "detail": "Creating new admin accounts is not allowed.",
                },
                status=status.HTTP_403_FORBIDDEN,
            )

        serializer = CameramanRegisterSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        return Response(_build_auth_payload(user), status=status.HTTP_201_CREATED)


class CameramanLoginView(APIView):
    """Authenticate the default admin or a cameraman by username/email and return JWT tokens + profile."""
    permission_classes = [permissions.AllowAny]

    @extend_schema(
        request=CameramanLoginSerializer,
        responses={200: CameramanAuthResponseSerializer},
    )
    def post(self, request):
        serializer = CameramanLoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        identifier = serializer.validated_data["username"].strip()
        password = serializer.validated_data["password"]

        login_username = identifier
        if "@" in identifier:
            matched_user = User.objects.filter(email__iexact=identifier).first()
            if matched_user:
                login_username = matched_user.username

        user = authenticate(request=request, username=login_username, password=password)
        if not user or not user.is_active:
            return Response(
                {"code": "invalid_credentials", "detail": "Invalid username/email or password."},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        return Response(_build_auth_payload(user), status=status.HTTP_200_OK)


class CameramanProfileView(APIView):
    """Get or update the currently authenticated user's profile."""
    permission_classes = [permissions.IsAuthenticated]

    @extend_schema(responses={200: CameramanProfileSerializer})
    def get(self, request):
        return Response(CameramanProfileSerializer(request.user).data, status=status.HTTP_200_OK)

    @extend_schema(
        request=CameramanProfileSerializer,
        responses={200: CameramanProfileSerializer},
    )
    def patch(self, request):
        serializer = CameramanProfileSerializer(request.user, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data, status=status.HTTP_200_OK)
