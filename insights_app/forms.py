from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import User


class SignupForm(UserCreationForm):
    class Meta:
        model = User
        fields = ("username", "password1", "password2")


from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth import get_user_model


class CaseInsensitiveAuthenticationForm(AuthenticationForm):
    """Accept the saved username regardless of letter case; also allow a unique email."""

    def clean(self):
        username = self.cleaned_data.get("username")
        password = self.cleaned_data.get("password")
        if username and password:
            User = get_user_model()
            matches = User._default_manager.filter(username__iexact=username)
            if matches.count() == 1:
                self.cleaned_data["username"] = matches.first().get_username()
            elif not matches.exists() and "@" in username:
                email_matches = User._default_manager.filter(email__iexact=username)
                if email_matches.count() == 1:
                    self.cleaned_data["username"] = email_matches.first().get_username()
        return super().clean()
