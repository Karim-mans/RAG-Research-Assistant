"""When a number written in a sentence is a value of its support: the same value, or the support's value rounded half
up to the decimals the sentence shows. Shared by the amount check (checking.py) and the outlet rule (outlets.py), so
an outlet's "$3.79" is EIA's 3.789360167 dollars in both."""

from decimal import ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal


def rounds_to(given, shown):
    """True when the support's value `given` is `shown` as written, or rounds half up to it, and not at an exact half
    where rounding half up and half to even disagree (3.785 is neither 3.79 nor 3.78). A value is never rounded to
    zero: "$0" or "0%" for $0.40 or 0.4% says there was nothing."""
    if shown == 0 and given != 0:
        return False
    places = Decimal(1).scaleb(shown.as_tuple().exponent)
    up, even = given.quantize(places, ROUND_HALF_UP), given.quantize(places, ROUND_HALF_EVEN)
    return up == even == shown


def same_number(shown, given):
    """Whether a sentence's number `shown` is the support's `given`, both bare digits with no unit ("3.79" and
    "3.789360167"). Only a number written with decimals is a rounding: without units a whole "4" would otherwise be
    read from 3.6% or $3.6."""
    if "." not in shown:
        return shown == given
    return rounds_to(Decimal(given), Decimal(shown))
