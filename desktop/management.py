from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QComboBox, QLineEdit, QListWidget, QTabWidget
from .widgets import button, card, label, table, rows, selected


class ManagementPage(QWidget):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.classes, self.teachers = [], []
        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        layout.addWidget(label('Classes & teachers', 'title'))
        layout.addWidget(label('Create class sections and assign teachers to the subjects they review.', 'muted'))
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
        self.username = QLineEdit(); self.username.setPlaceholderText('e.g. priya.sharma')
        self.username.setMaxLength(64)
        self.password = QLineEdit(); self.password.setPlaceholderText('Password (12+ characters)')
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.add_teacher = button('Create teacher', True)
        self.add_teacher.clicked.connect(self.create_teacher)
        for text, item in (('Teacher name', self.name), ('Username', self.username), ('Password', self.password)):
            field = QVBoxLayout()
            field.setSpacing(4)
            field.addWidget(label(text, 'muted'))
            field.addWidget(item)
            form.addLayout(field, 1)
        form.addWidget(self.add_teacher, alignment=Qt.AlignmentFlag.AlignBottom)
        create_box.addLayout(form)
        create_box.addWidget(label('Create the teacher, then assign their class sections and subjects below.', 'muted'))
        box.addWidget(create_card)
        split = QHBoxLayout()
        teacher_card, teacher_box = card('Teachers')
        self.teacher_table = table(['Teacher', 'Sign-in', 'Assignments'])
        self.teacher_table.itemSelectionChanged.connect(self.show_assignments)
        teacher_box.addWidget(self.teacher_table)
        split.addWidget(teacher_card, 2)
        assignment_card, right = card('Teacher assignments')
        self.assignment_help = label('Select a teacher to manage their assignments.', 'muted', True)
        right.addWidget(self.assignment_help)
        right.addWidget(label('Web username'))
        self.edit_username = QLineEdit()
        self.edit_username.setMaxLength(64)
        self.edit_username.setPlaceholderText('Assign a username')
        right.addWidget(self.edit_username)
        right.addWidget(label('Class and section'))
        self.assignment_class = QComboBox()
        right.addWidget(self.assignment_class)
        right.addWidget(label('Subject'))
        self.assignment_subject = QLineEdit()
        self.assignment_subject.setMaxLength(200)
        self.assignment_subject.setPlaceholderText('e.g. Science')
        right.addWidget(self.assignment_subject)
        assignment_actions = QHBoxLayout()
        self.add_assignment = button('Add assignment')
        self.add_assignment.clicked.connect(self.add_class_subject)
        assignment_actions.addWidget(self.add_assignment)
        self.remove_assignment = button('Remove selected')
        self.remove_assignment.clicked.connect(self.remove_class_subject)
        assignment_actions.addWidget(self.remove_assignment)
        right.addLayout(assignment_actions)
        self.assignment_list = QListWidget()
        right.addWidget(self.assignment_list)
        self.draft_assignments = []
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
            self.assignment_class.clear()
            for classroom in sorted(self.classes, key=lambda item: item['name']):
                self.assignment_class.addItem(classroom['name'], classroom['id'])
            rows(self.teacher_table, [(t['id'], [t['name'], t.get('username') or t.get('email'),
                                                 len(t.get('assignments', t['class_ids']))]) for t in self.teachers])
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
        payload = {'name': self.name.text().strip(), 'username': self.username.text().strip(), 'password': self.password.text()}
        if not payload['name'] or not payload['username'] or len(payload['password']) < 12:
            self.app.notify('Enter name, username and a password of at least 12 characters.'); return
        self.add_teacher.setEnabled(False)
        def done(result):
            self.name.clear(); self.username.clear(); self.password.clear()
            self.app.notify('Teacher created. Select them to assign class sections and subjects.'); self.refresh()
        self.app.submit(lambda: self.app.client.request('POST', '/admin/teachers', json=payload), done,
                        finished=lambda: self.add_teacher.setEnabled(True))

    def show_assignments(self):
        teacher_id = selected(self.teacher_table)
        teacher = next((t for t in self.teachers if t['id'] == teacher_id), None)
        self.assignment_help.setText(f"Manage assignments for {teacher['name']}." if teacher else 'Select a teacher to manage their assignments.')
        self.edit_username.setText((teacher.get('username') or '') if teacher else '')
        self.assignment_subject.clear()
        self.draft_assignments = list(teacher.get('assignments', []) if teacher else [])
        for widget in (self.edit_username, self.assignment_class, self.assignment_subject,
                       self.add_assignment, self.remove_assignment, self.save_assignments):
            widget.setEnabled(teacher is not None)
        self.render_assignments()

    def render_assignments(self):
        names = {item['id']: item['name'] for item in self.classes}
        self.assignment_list.clear()
        for assignment in self.draft_assignments:
            classroom = names[assignment['class_id']]
            self.assignment_list.addItem(f"{classroom} · {assignment['subject'] or 'All subjects'}")

    def add_class_subject(self):
        class_id = self.assignment_class.currentData()
        subject = self.assignment_subject.text().strip()
        if not class_id or not subject:
            self.app.notify('Choose a class and section and enter a subject.')
            return
        for assignment in self.draft_assignments:
            if assignment['class_id'] == class_id and (assignment['subject'] or '').lower() == subject.lower():
                self.app.notify('This class and subject are already assigned.')
                return
        self.draft_assignments = [a for a in self.draft_assignments if a['class_id'] != class_id or a['subject']]
        self.draft_assignments.append({'class_id': class_id, 'subject': subject})
        self.assignment_subject.clear()
        self.render_assignments()

    def remove_class_subject(self):
        index = self.assignment_list.currentRow()
        if index >= 0:
            self.draft_assignments.pop(index)
            self.render_assignments()

    def assign(self):
        teacher_id = selected(self.teacher_table)
        if not teacher_id:
            return
        payload = {'assignments': list(self.draft_assignments)}
        username = self.edit_username.text().strip()
        if username:
            payload['username'] = username
        self.save_assignments.setEnabled(False)
        def done(result):
            self.app.notify('Teacher assignments saved.'); self.refresh()
        self.app.submit(lambda: self.app.client.request('PUT', f'/admin/teachers/{teacher_id}/assignments', json=payload),
                        done, finished=lambda: self.save_assignments.setEnabled(bool(selected(self.teacher_table))))
