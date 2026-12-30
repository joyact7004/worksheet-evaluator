from PyQt6.QtCore import Qt, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QComboBox, QLineEdit, QListWidget, QMessageBox, QTabWidget
from backend.models import clean_username
from .widgets import button, card, label, table, rows, selected


class ManagementPage(QWidget):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.classes, self.teachers = [], []
        self.editing_teacher = None
        self.teacher_busy = False
        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        layout.addWidget(label('Classes & teachers', 'title'))
        layout.addWidget(label('Create class sections and assign teachers to the subjects they review.', 'muted'))
        school = button('Manage test courses, student rolls and identity review')
        school.clicked.connect(lambda: QDesktopServices.openUrl(
            QUrl(str(self.app.client.http.base_url).rstrip('/') + '/lab/school')))
        layout.addWidget(school)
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
        self.add_class = button('Add class', tone='success')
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
        create_card, create_box = card('Teacher account')
        form = QHBoxLayout()
        self.name = QLineEdit(); self.name.setPlaceholderText('Teacher name')
        self.name.setMaxLength(150)
        self.username = QLineEdit(); self.username.setPlaceholderText('e.g. priya.sharma')
        self.username.setMaxLength(64)
        self.password = QLineEdit(); self.password.setPlaceholderText('Password')
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.password.setMaxLength(1024)
        self.add_teacher = button('Create teacher', tone='success')
        self.add_teacher.clicked.connect(self.save_teacher)
        self.cancel_edit = button('Cancel edit')
        self.cancel_edit.clicked.connect(self.reset_teacher_form)
        self.cancel_edit.hide()
        for text, item in (('Teacher name', self.name), ('Username', self.username), ('Password', self.password)):
            field = QVBoxLayout()
            field.setSpacing(4)
            field.addWidget(label(text, 'muted'))
            field.addWidget(item)
            form.addLayout(field, 1)
        form.addWidget(self.add_teacher, alignment=Qt.AlignmentFlag.AlignBottom)
        form.addWidget(self.cancel_edit, alignment=Qt.AlignmentFlag.AlignBottom)
        create_box.addLayout(form)
        self.account_help = label('Set the username and password the teacher will use to sign in.', 'muted', True)
        self.teacher_status = label('', 'muted', True)
        self.teacher_status.setTextFormat(Qt.TextFormat.PlainText)
        self.teacher_status.hide()
        create_box.addWidget(self.account_help)
        create_box.addWidget(self.teacher_status)
        box.addWidget(create_card)
        split = QHBoxLayout()
        teacher_card, teacher_box = card('Teachers')
        self.teacher_table = table(['Teacher', 'Sign-in', 'Assignments'])
        self.teacher_table.itemSelectionChanged.connect(self.show_assignments)
        teacher_box.addWidget(self.teacher_table)
        account_actions = QHBoxLayout()
        self.edit_teacher = button('Edit teacher', tone='info')
        self.edit_teacher.clicked.connect(self.begin_teacher_edit)
        self.delete_teacher = button('Delete teacher', tone='danger')
        self.delete_teacher.clicked.connect(self.confirm_teacher_delete)
        account_actions.addWidget(self.edit_teacher)
        account_actions.addWidget(self.delete_teacher)
        account_actions.addStretch()
        teacher_box.addLayout(account_actions)
        split.addWidget(teacher_card, 2)
        assignment_card, right = card('Teacher assignments')
        self.assignment_help = label('Select a teacher to manage their assignments.', 'muted', True)
        right.addWidget(self.assignment_help)
        right.addWidget(label('Class and section'))
        self.assignment_class = QComboBox()
        right.addWidget(self.assignment_class)
        right.addWidget(label('Subject'))
        self.assignment_subject = QLineEdit()
        self.assignment_subject.setMaxLength(200)
        self.assignment_subject.setPlaceholderText('e.g. Science')
        right.addWidget(self.assignment_subject)
        assignment_actions = QHBoxLayout()
        self.add_assignment = button('Add assignment', tone='success')
        self.add_assignment.clicked.connect(self.add_class_subject)
        assignment_actions.addWidget(self.add_assignment)
        self.remove_assignment = button('Remove selected', tone='danger')
        self.remove_assignment.clicked.connect(self.remove_class_subject)
        assignment_actions.addWidget(self.remove_assignment)
        right.addLayout(assignment_actions)
        self.assignment_list = QListWidget()
        right.addWidget(self.assignment_list)
        self.draft_assignments = []
        self.save_assignments = button('Save assignments', tone='success')
        self.save_assignments.clicked.connect(self.assign)
        right.addWidget(self.save_assignments)
        split.addWidget(assignment_card, 1)
        box.addLayout(split, 1)
        tabs.addTab(teacher, 'Teachers && assignments')
        self.set_teacher_controls()

    def refresh(self, select_teacher_id=None):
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
            if select_teacher_id:
                for index, teacher in enumerate(self.teachers):
                    if teacher['id'] == select_teacher_id:
                        self.teacher_table.selectRow(index)
                        break
            self.show_assignments()
        self.app.submit(fetch, apply, error=lambda message: self.set_teacher_status(f'Could not load teachers. {message}', error=True))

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

    def selected_teacher(self):
        teacher_id = selected(self.teacher_table)
        return next((teacher for teacher in self.teachers if teacher['id'] == teacher_id), None)

    def set_teacher_status(self, message, *, error=False):
        self.teacher_status.setStyleSheet('color: #A03838' if error else '')
        self.teacher_status.setText(message)
        self.teacher_status.setVisible(bool(message))

    def set_teacher_controls(self):
        editing = self.editing_teacher is not None
        can_select = not self.teacher_busy and not editing
        has_selection = can_select and self.selected_teacher() is not None
        self.teacher_table.setEnabled(can_select)
        for widget in (self.edit_teacher, self.delete_teacher, self.assignment_class, self.assignment_subject,
                       self.add_assignment, self.remove_assignment, self.save_assignments):
            widget.setEnabled(has_selection)
        for widget in (self.name, self.username, self.password, self.add_teacher, self.cancel_edit):
            widget.setEnabled(not self.teacher_busy)

    def reset_teacher_form(self):
        self.editing_teacher = None
        self.name.clear()
        self.username.clear()
        self.password.clear()
        self.password.setPlaceholderText('Password')
        self.add_teacher.setText('Create teacher')
        self.cancel_edit.hide()
        self.account_help.setText('Set the username and password the teacher will use to sign in.')
        self.set_teacher_status('')
        self.set_teacher_controls()

    def begin_teacher_edit(self):
        teacher = self.selected_teacher()
        if teacher is None:
            return
        self.editing_teacher = teacher['id']
        self.name.setText(teacher['name'])
        self.username.setText(teacher.get('username') or '')
        self.password.clear()
        self.password.setPlaceholderText('Leave blank to keep password')
        self.add_teacher.setText('Save teacher')
        self.cancel_edit.show()
        self.account_help.setText('Editing the selected account. A new password signs the teacher out of their current sessions.')
        self.set_teacher_status('')
        self.set_teacher_controls()
        self.name.setFocus()

    def save_teacher(self):
        if self.teacher_busy:
            return
        teacher_id = self.editing_teacher
        name, username, password = self.name.text().strip(), self.username.text().strip(), self.password.text()
        if not name or (not teacher_id and not username):
            self.set_teacher_status('Enter the teacher name and username.', error=True)
            return
        if username:
            try:
                username = clean_username(username)
            except ValueError as exc:
                self.set_teacher_status(str(exc), error=True)
                return
        if not teacher_id and not password:
            self.set_teacher_status('Enter a password.', error=True)
            return
        payload = {'name': name}
        if username:
            payload['username'] = username
        if password:
            payload['password'] = password

        def done(result):
            self.reset_teacher_form()
            self.set_teacher_status('Teacher updated.' if teacher_id else 'Teacher created. Assign a class and subject below.')
            self.refresh(select_teacher_id=result['id'])

        method, path = ('PUT', f'/admin/teachers/{teacher_id}') if teacher_id else ('POST', '/admin/teachers')
        self.teacher_action(method, path, 'Saving teacher…' if teacher_id else 'Creating teacher…', done, json=payload)

    def confirm_teacher_delete(self):
        teacher = self.selected_teacher()
        if teacher is None:
            return
        dialog = QMessageBox(self)
        dialog.setWindowTitle('Delete teacher')
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setText(f"Delete {teacher['name']}? Their sign-in and assignments will be removed. Past reviews will be kept.")
        dialog.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel)
        dialog.setDefaultButton(QMessageBox.StandardButton.Cancel)
        if dialog.exec() != QMessageBox.StandardButton.Yes:
            return

        def done(_):
            self.set_teacher_status('Teacher deleted. Past reviews are still available.')
            self.refresh()

        self.teacher_action('DELETE', f"/admin/teachers/{teacher['id']}", 'Deleting teacher…', done)

    def teacher_action(self, method, path, progress, done, **kwargs):
        self.teacher_busy = True
        self.set_teacher_status(progress)
        self.set_teacher_controls()

        def failed(message):
            if ('Extra inputs are not permitted' in message and method == 'POST') or 'HTTP 405' in message:
                message = 'The connected backend may be out of date. Check that the latest version is deployed.'
            elif 'ReadTimeout' in message:
                message = 'The server took too long to respond. Refresh the teacher list before trying again.'
            self.set_teacher_status(f'Could not complete the action. {message}', error=True)

        def finished():
            self.teacher_busy = False
            self.set_teacher_controls()

        client = self.app.client
        self.app.submit(lambda: client.request(method, path, timeout=90, **kwargs), done, error=failed, finished=finished)

    def show_assignments(self):
        teacher = self.selected_teacher()
        self.assignment_help.setText(f"Manage assignments for {teacher['name']}." if teacher else 'Select a teacher to manage their assignments.')
        self.assignment_subject.clear()
        self.draft_assignments = list(teacher.get('assignments', []) if teacher else [])
        self.set_teacher_controls()
        self.render_assignments()

    def render_assignments(self):
        names = {item['id']: item['name'] for item in self.classes}
        self.assignment_list.clear()
        for assignment in self.draft_assignments:
            classroom = names.get(assignment['class_id'], assignment['class_id'])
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
        def done(_):
            self.set_teacher_status('Teacher assignments saved.')
            self.refresh(select_teacher_id=teacher_id)
        self.teacher_action('PUT', f'/admin/teachers/{teacher_id}/assignments', 'Saving assignments…', done, json=payload)
