import os, sys


def FindHome():
    # Эта строка комментария намеренно длиннее семидесяти двух символов профиля.
    return os.path.expanduser("~") if sys.platform else None
