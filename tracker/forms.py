"""ModelForms and forms: data entry plus server-side validation."""
from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import User

from .models import Component, Listing, PriceAlert, Seller


class SignupForm(UserCreationForm):
    email = forms.EmailField(required=True)

    class Meta:
        model = User
        fields = ["username", "email", "password1", "password2"]

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("An account with this email already exists.")
        return email


class ComponentForm(forms.ModelForm):
    class Meta:
        model = Component
        fields = ["category", "brand", "model_name", "specs", "image", "is_featured"]
        widgets = {
            "specs": forms.Textarea(attrs={"rows": 5, "placeholder": "Memory: 8GB GDDR6\nInterface: PCIe 4.0 x8"}),
            "image": forms.ClearableFileInput(attrs={"accept": "image/*"}),
        }

    def clean_model_name(self):
        return self.cleaned_data["model_name"].strip()


class SellerForm(forms.ModelForm):
    class Meta:
        model = Seller
        fields = ["name", "website", "fetch_method", "json_url", "is_active"]

    def clean(self):
        data = super().clean()
        if data.get("fetch_method") == Seller.JSON and not data.get("json_url"):
            self.add_error("json_url", "A JSON address is required for the JSON fetch method.")
        return data


class ListingForm(forms.ModelForm):
    class Meta:
        model = Listing
        fields = ["component", "seller", "product_handle", "url", "current_price", "in_stock"]

    def clean_current_price(self):
        price = self.cleaned_data["current_price"]
        if price <= 0:
            raise forms.ValidationError("Price must be greater than zero.")
        return price


class PriceAlertForm(forms.ModelForm):
    """Used by the AJAX 'Track this price' call. The user is set in the view, not by the client."""

    class Meta:
        model = PriceAlert
        fields = ["component", "target_price"]

    def clean_target_price(self):
        price = self.cleaned_data["target_price"]
        if price <= 0:
            raise forms.ValidationError("Target price must be greater than zero.")
        if price > 10_000_000:
            raise forms.ValidationError("That target price looks too high.")
        return price
