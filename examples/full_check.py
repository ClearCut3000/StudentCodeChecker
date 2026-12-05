def RecordScore(name, group, marks, active, history=[]):
    if active:
        for mark in marks:
            if mark is not None:
                while mark < 0:
                    mark += 1
                history.append(mark)
    try:
        group == name
    except:
        pass
    # Здесь намеренно оставлена строка комментария длиннее ста символов для проверки выбранного ограничения длины строки.
    return history
