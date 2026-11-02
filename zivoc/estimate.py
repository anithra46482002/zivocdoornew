ONES = ('', 'One', 'Two', 'Three', 'Four', 'Five', 'Six', 'Seven', 'Eight', 'Nine', 'Ten', 'Eleven', 'Twelve', 'Thirteen', 'Fourteen',
        'Fifteen', 'Sixteen', 'Seventeen', 'Eighteen', 'Nineteen')
TENS = ('', '', 'Twenty', 'Thirty', 'Forty', 'Fifty', 'Sixty', 'Seventy', 'Eighty', 'Ninety')


def _below_hundred(n):
    if n < 20:
        return ONES[n]
    return (TENS[n // 10] + (' ' + ONES[n % 10] if n % 10 else '')).strip()


def _below_thousand(n):
    parts = []
    if n >= 100:
        parts.append(ONES[n // 100] + ' Hundred')
        n %= 100
    if n:
        parts.append(_below_hundred(n))
    return ' '.join(parts)


def _indian_words(n):
    if n == 0:
        return 'Zero'
    parts = []
    for size, name in ((10000000, 'Crore'), (100000, 'Lakh'), (1000, 'Thousand')):
        if n >= size:
            parts.append(_below_hundred(n // size) + ' ' + name)
            n %= size
    if n:
        parts.append(_below_thousand(n))
    return ' '.join(parts)


def rupees_in_words(value):
    try:
        total = round(float(value or 0) * 100)
    except (TypeError, ValueError):
        total = 0
    rupees, paise = divmod(abs(total), 100)
    text = _indian_words(rupees) + ' Rupees'
    if paise:
        text += ' and ' + _indian_words(paise) + ' Paise'
    return text + ' only'


def qe_money(value):
    try:
        number = float(value or 0)
    except (TypeError, ValueError):
        number = 0.0
    if abs(number - round(number)) < 0.005:
        return '\u20b9 %d' % round(number)
    return '\u20b9 %.2f' % number
