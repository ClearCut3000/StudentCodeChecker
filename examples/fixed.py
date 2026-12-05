def add_student(record, students=None):
    if students is None:
        students = []
    students.append(record)
    return students
