import math
from rest_framework import serializers

class FiniteFloatField(serializers.FloatField):
    def to_internal_value(self,data):
        if isinstance(data,bool):
            raise serializers.ValidationError('A finite number is required, not a boolean.')
        number = super().to_internal_value(data)
        if not math.isfinite(number):
            raise serializers.ValidationError('A finite number is required.')
        return number
