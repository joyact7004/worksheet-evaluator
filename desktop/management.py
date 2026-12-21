from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QTabWidget
from .widgets import button, card, label, table, rows, selected


class ManagementPage(QWidget):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.classes, self.teachers = [], []
        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        layout.addWidget(label('Classes & teachers', 'title'))
        layout.addWidget(label('Create class sections and control which classes each teacher can review.', 'muted'))
        tabs = QTabWidget()
        layout.addWidget(tabs)
        classroom = QWidget()
        box = QHBoxLayout(classroom)
        box.setContentsMargins(14, 14, 14, 14)
        box.setSpacing(12)
        form_card, form = card('Add a class and section')
        form.addWidget(label('Create a class section for student uploads and teacher assignment.', 'muted', True))
        form.addWidget(label('Class'))
        self.class_name = QLineEdit()
        self.class_name.setPlaceholderText('Class, e.g. 6 or Class 6')
        form.addWidget(self.class_name)
        form.addWidget(label('Section'))
        self.section = QLineEdit()
        self.section.setPlaceholderText('Section, e.g. A')
        form.addWidget(self.section)
        self.add_class = button('Add class', True)
        self.add_class.clicked.connect(self.create_class)
        form.addWidget(self.add_class)
        form.addStretch()
        box.addWidget(form_card, 1)
        class_card, class_box = card('Classes in your center')
        self.class_table = table(['Available class and section'])
        class_box.addWidget(self.class_table)
        box.addWidget(class_card, 2)
        tabs.addTab(classroom, 'Classes && sections')
        teacher = QWidget()
        box = QVBoxLayout(teacher)
        box.setContentsMargins(14, 14, 14, 14)
        box.setSpacing(12)
        create_card, create_box = card('Add teacher')
        form = QHBoxLayout()
        self.name = QLineEdit(); self.name.setPlaceholderText('Teacher name')
        self.email = QLineEdit(); self.email.setPlaceholderText('Email')
        self.password = QLineEdit(); self.password.setPlaceholderText('Password (12+ characters)')
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.add_teacher = button('Create teacher', True)
        self.add_teacher.clicked.connect(self.create_teacher)
        for text, item in (('Teacher name', self.name), ('Email address', self.email), ('Password', self.password)):
            field = QVBoxLayout()
            field.setSpacing(4)
            field.addWidget(label(text, 'muted'))
            field.addWidget(item)
            form.addLayout(field, 1)
        form.addWidget(self.add_teacher, alignment=Qt.AlignmentFlag.AlignBottom)
        create_box.addLayout(form)
        create_box.addWidget(label('Create the teacher, then select their classes below.', 'muted'))
        box.addWidget(create_card)
        split = QHBoxLayout()
        teacher_card, teacher_box = card('Teachers')
        self.teacher_table = table(['Teacher', 'Email', 'Classes'])
        self.teacher_table.itemSelectionChanged.connect(self.show_assignments)
        teacher_box.addWidget(self.teacher_table)
        split.addWidget(teacher_card, 2)
        assignment_card, right = card('Assigned classes')
        self.assignment_help = label('Select a teacher to manage their classes.', 'muted', True)
        right.addWidget(self.assignment_help)
        self.assignment_list = QListWidget()
        right.addWidget(self.assignment_list)
        self.save_assignments = button('Save assignments', True)
        self.save_assignments.clicked.connect(self.assign)
        right.addWidget(self.save_assignments)
        split.addWidget(assignment_card, 1)
        box.addLayout(split, 1)
        tabs.addTab(teacher, 'Teachers && assignments')

    def refresh(self):
        client = self.app.client
        def fetch():
            return client.request('GET', '/classes'), client.request('GET', '/admin/teachers')
        def apply(data):
            self.classes, self.teachers = data
            rows(self.class_table, [(c['id'], [c['name']]) for c in self.classes])
            rows(self.teacher_table, [(t['id'], [t['name'], t['email'], len(t['class_ids'])]) for t in self.teachers])
            self.show_assignments()
        self.app.submit(fetch, apply)

    def create_class(self):
        payload = {'class_name': self.class_name.text().strip(), 'section': self.section.text().strip()}
        if not all(payload.values()):
            self.app.notify('Enter both class and section.'); return
        self.add_class.setEnabled(False)
        def done(result):
            self.class_name.clear(); self.section.clear()
            self.app.notify(result['name'] + ' added.'); self.refresh()
        self.app.submit(lambda: self.app.client.request('POST', '/admin/classes', json=payload), done,
                        finished=lambda: self.add_class.setEnabled(True))

    def create_teacher(self):
        payload = {'name': self.name.text().strip(), 'email': self.email.text().strip(), 'password': self.password.text(), 'class_ids': []}
        if not payload['name'] or not payload['email'] or len(payload['password']) < 12:
            self.app.notify('Enter name, email and a password of at least 12 characters.'); return
        self.add_teacher.setEnabled(False)
        def done(result):
            self.name.clear(); self.email.clear(); self.password.clear()
            self.app.notify('Teacher created. Select them to assign classes.'); self.refresh()
        self.app.submit(lambda: self.app.client.request('POST', '/admin/teachers', json=payload), done,
                        finished=lambda: self.add_teacher.setEnabled(True))

    def show_assignments(self):
        teacher_id = selected(self.teacher_table)
        teacher = next((t for t in self.teachers if t['id'] == teacher_id), None)
        self.assignment_list.clear()
        self.save_assignments.setEnabled(teacher is not None)
        self.assignment_help.setText(f"Choose classes for {teacher['name']}." if teacher else 'Select a teacher to manage their classes.')
        if not teacher:
            return
        for classroom in self.classes:
            item = QListWidgetItem(classroom['name'])
            item.setData(Qt.ItemDataRole.UserRole, classroom['id'])
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if classroom['id'] in teacher['class_ids'] else Qt.CheckState.Unchecked)
            self.assignment_list.addItem(item)

    def assign(self):
        teacher_id = selected(self.teacher_table)
        if not teacher_id:
            return
        ids = [self.assignment_list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.assignment_list.count())
               if self.assignment_list.item(i).checkState() == Qt.CheckState.Checked]
        self.save_assignments.setEnabled(False)
        def done(result):
            self.app.notify('Teacher assignments saved.'); self.refresh()
        self.app.submit(lambda: self.app.client.request('PUT', f'/admin/teachers/{teacher_id}/classes', json={'class_ids': ids}),
                        done, finished=lambda: self.save_assignments.setEnabled(True))
