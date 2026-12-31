from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import ClassVar, Literal

from rich.text import Text
from textual import events, work
from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.color import Gradient
from textual.containers import Grid, Horizontal, Vertical
from textual.content import Content
from textual.screen import ModalScreen
from textual.theme import Theme
from textual.widgets import Button, DataTable, Footer, Header, Input, Label, ProgressBar, Select, Static
from textual.worker import Worker, WorkerState

from doost.address import Address, format_birthday, parse_birthday
from doost.plugins.io import ProgressCallback
from doost.services import AddressFilters, AddressService

type FileAction = Literal["import", "export"]

DOOSTAN_THEME = Theme(
    name="doostan",
    primary="#f2b84b",
    secondary="#5fd0b3",
    accent="#f07f4f",
    foreground="#f3efe6",
    background="#101319",
    surface="#171d26",
    panel="#1f2834",
    success="#5fd0b3",
    warning="#f2b84b",
    error="#f0646f",
    dark=True,
)
TRANSFER_PROGRESS_GRADIENT = Gradient.from_colors("#f2b84b", "#f07f4f", "#5fd0b3", quality=80)
FILTER_FIELD_OPTIONS = (
    ("Name", "name"),
    ("Email", "email"),
    ("Birthday", "birthday"),
    ("Phone", "phone"),
    ("Mobile", "mobile"),
    ("Address", "address"),
    ("Custom", "custom"),
)
FILTER_FIELD_LABELS: frozendict[str, str] = frozendict((value, label) for label, value in FILTER_FIELD_OPTIONS)
FILTER_FIELD_PLACEHOLDERS: frozendict[str, str] = frozendict(
    name="Name contains…",
    email="Email contains…",
    birthday="YYYY-MM-DD",
    phone="Phone contains…",
    mobile="Mobile contains…",
    address="Address contains…",
    custom="Custom contains…",
)
DEFAULT_FILTER_FIELD = "name"
EMPTY_VALUE = Content.styled("—", "dim")


def format_address_details(entry: Address) -> Content:
    """Render an address as aligned label/value lines.

    Values are inserted as plain text, so user data such as ``[b]`` is never parsed as markup.
    """
    rows = (
        ("Name", entry.name),
        ("Email", entry.email),
        ("Birthday", format_birthday(entry.birthday)),
        ("Phone", entry.phone),
        ("Mobile", entry.mobile),
        ("Address", entry.address),
        ("Custom", entry.custom),
        ("Notes", entry.notes),
        ("ID", str(entry.id or "")),
    )
    return Content("\n").join(Content.assemble((f"{label:<9}", "dim"), value or EMPTY_VALUE) for label, value in rows)


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}es"


@dataclass(slots=True, frozen=True)
class AddressFormData:
    name: str
    email: str
    birthday: date | None
    address: str
    phone: str
    mobile: str
    custom: str
    notes: str


@dataclass(slots=True, frozen=True)
class FileActionData:
    file_format: str
    path: str


@dataclass(slots=True, frozen=True)
class FileActionOutcome:
    action: FileAction
    path: Path


class AddressDetailScreen(ModalScreen[None]):
    BINDINGS: ClassVar[list[BindingType]] = [Binding("escape", "cancel", "Close")]

    def __init__(self, entry: Address) -> None:
        super().__init__()
        self.entry = entry

    def compose(self) -> ComposeResult:
        with Vertical(id="modal-dialog", classes="details-dialog"):
            yield Label(Content(self.entry.name), id="modal-title")
            yield Static(format_address_details(self.entry), id="detail-content")
            with Horizontal(classes="dialog-buttons"):
                yield Button("Close", id="close", variant="primary")

    def on_mount(self) -> None:
        self.query_one("#close", Button).focus()

    def action_cancel(self) -> None:
        self.dismiss(None)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "close":
            self.dismiss(None)


class ConfirmScreen(ModalScreen[bool]):
    BINDINGS: ClassVar[list[BindingType]] = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, question: Content) -> None:
        super().__init__()
        self.question = question

    def compose(self) -> ComposeResult:
        with Vertical(id="modal-dialog", classes="confirm-dialog"):
            yield Label(self.question, id="modal-title")
            yield Static("This cannot be undone.", classes="dialog-hint")
            with Horizontal(classes="dialog-buttons"):
                yield Button("Cancel", id="cancel")
                yield Button("Delete", id="confirm", variant="error")

    def on_mount(self) -> None:
        # Focus the harmless choice so a stray Enter does not delete data.
        self.query_one("#cancel", Button).focus()

    def action_cancel(self) -> None:
        self.dismiss(False)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "confirm")


class AddressFormScreen(ModalScreen[AddressFormData | None]):
    BINDINGS: ClassVar[list[BindingType]] = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, title: str, entry: Address | None = None) -> None:
        super().__init__()
        self.screen_title = title
        self.entry = entry

    def _field(self, field_id: str, label: str, value: str, placeholder: str = "") -> Input:
        field_input = Input(value=value, placeholder=placeholder, id=f"address-{field_id}")
        field_input.border_title = label
        return field_input

    def compose(self) -> ComposeResult:
        entry = self.entry
        with Vertical(id="modal-dialog", classes="address-form"):
            yield Label(self.screen_title, id="modal-title")
            with Grid(classes="form-grid"):
                yield self._field("name", "Name *", entry.name if entry else "")
                yield self._field("email", "Email *", entry.email if entry else "")
                yield self._field(
                    "birthday", "Birthday", format_birthday(entry.birthday) if entry else "", "YYYY-MM-DD"
                )
                yield self._field("phone", "Phone", entry.phone if entry else "")
                yield self._field("mobile", "Mobile", entry.mobile if entry else "")
                yield self._field("custom", "Custom", entry.custom if entry else "", "client;family")
                yield self._field("address", "Postal address", entry.address if entry else "")
                yield self._field("notes", "Notes", entry.notes if entry else "")
            with Horizontal(classes="dialog-buttons"):
                yield Button("Cancel", id="cancel")
                yield Button("Save", id="save", variant="primary")

    def on_mount(self) -> None:
        self.query_one("#address-name", Input).focus()

    def action_cancel(self) -> None:
        self.dismiss(None)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        self._submit()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.dismiss(None)
            return
        self._submit()

    def _value(self, field_id: str) -> str:
        return self.query_one(f"#address-{field_id}", Input).value.strip()

    def _submit(self) -> None:
        name = self._value("name")
        email = self._value("email")
        if not name or not email:
            self.notify("Name and email are required.", severity="error")
            return

        try:
            birthday = parse_birthday(self._value("birthday"))
        except ValueError:
            self.notify("Birthday must use YYYY-MM-DD.", severity="error")
            self.query_one("#address-birthday", Input).focus()
            return

        self.dismiss(
            AddressFormData(
                name=name,
                email=email,
                birthday=birthday,
                address=self._value("address"),
                phone=self._value("phone"),
                mobile=self._value("mobile"),
                custom=self._value("custom"),
                notes=self._value("notes"),
            )
        )


class FileActionScreen(ModalScreen[FileActionData | None]):
    BINDINGS: ClassVar[list[BindingType]] = [Binding("escape", "cancel", "Cancel")]

    def __init__(
        self,
        title: str,
        formats: list[str],
        default_path: str = "",
        *,
        fixed_format: str | None = None,
    ) -> None:
        super().__init__()
        self.screen_title = title
        self.formats = formats
        self.default_path = default_path
        self.fixed_format = fixed_format

    def _path_placeholder(self) -> str:
        file_format = self.fixed_format or self.formats[0]
        return f"/path/to/file.{file_format}"

    def compose(self) -> ComposeResult:
        options = [(file_format.upper(), file_format) for file_format in self.formats]

        with Vertical(id="modal-dialog", classes="file-form"):
            yield Label(self.screen_title, id="modal-title")
            if self.fixed_format is None:
                yield Label("Format", classes="field-label")
                yield Select(options, allow_blank=False, value=self.formats[0], id="file-format")
            path_input = Input(value=self.default_path, placeholder=self._path_placeholder(), id="file-path")
            path_input.border_title = "File path"
            yield path_input
            with Horizontal(classes="dialog-buttons"):
                yield Button("Cancel", id="cancel")
                yield Button("Run", id="submit", variant="primary")

    def on_mount(self) -> None:
        self.query_one("#file-path", Input).focus()

    def action_cancel(self) -> None:
        self.dismiss(None)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        self._submit()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.dismiss(None)
            return
        self._submit()

    def _submit(self) -> None:
        file_format = self.fixed_format or str(self.query_one("#file-format", Select).value)
        path = self.query_one("#file-path", Input).value.strip()

        if not path:
            self.notify("A file path is required.", severity="error")
            return

        self.dismiss(FileActionData(file_format=file_format, path=path))


class FileTransferProgressScreen(ModalScreen[None]):
    def __init__(self, title: str, subtitle: str, pending_message: str) -> None:
        super().__init__()
        self.screen_title = title
        self.subtitle = subtitle
        self.pending_message = pending_message

    def compose(self) -> ComposeResult:
        with Vertical(id="modal-dialog", classes="progress-dialog"):
            yield Label(self.screen_title, id="modal-title")
            yield Static(Content(self.subtitle), id="progress-subtitle")
            yield ProgressBar(total=None, id="transfer-progress", gradient=TRANSFER_PROGRESS_GRADIENT)
            yield Static(self.pending_message, id="progress-status")

    def update_progress(self, completed: int, total: int | None) -> None:
        if not self.is_mounted:
            return

        self.query_one("#transfer-progress", ProgressBar).update(total=total, progress=completed)
        self.query_one("#progress-status", Static).update(self._status_text(completed, total))

    def _status_text(self, completed: int, total: int | None) -> str:
        if total is None:
            return self.pending_message

        noun = "address" if total == 1 else "addresses"
        return f"{completed} of {total} {noun}"


class DoostanApp(App[None]):
    CSS_PATH = "tui.tcss"
    TITLE = "Doostan"
    SUB_TITLE = "Address book"
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("q", "quit", "Quit"),
        Binding("slash", "focus_search", "Search", key_display="/"),
        Binding("r", "refresh", "Refresh", show=False),
        Binding("a", "add_address", "Add"),
        Binding("e", "edit_address", "Edit"),
        Binding("d", "delete_address", "Delete"),
        Binding("i", "import_addresses", "Import"),
        Binding("x", "export_addresses", "Export"),
    ]

    def __init__(self, db_path: Path) -> None:
        super().__init__()
        self.service = AddressService(db_path)
        self.addresses: list[Address] = []
        self.selected_address_id: int | None = None
        self._file_action_worker: Worker[FileActionOutcome] | None = None
        self._file_action_screen: FileTransferProgressScreen | None = None
        self._open_details_on_row_select = False

    def compose(self) -> ComposeResult:
        file_menu_options = [(file_format.upper(), file_format) for file_format in self.service.available_formats()]

        yield Header(show_clock=True, icon="◆")
        with Horizontal(id="app-shell"):
            with Vertical(id="sidebar"):
                yield Static("No address selected.", id="details", classes="panel")
                with Vertical(id="search-panel", classes="panel"):
                    with Horizontal(classes="filter-row"):
                        yield Select(
                            FILTER_FIELD_OPTIONS, allow_blank=False, value=DEFAULT_FILTER_FIELD, id="filter-field"
                        )
                        yield Input(placeholder=FILTER_FIELD_PLACEHOLDERS[DEFAULT_FILTER_FIELD], id="filter-value")
                    with Horizontal(classes="button-row"):
                        yield Button("Apply", id="apply-filters", variant="primary", compact=True)
                        yield Button("Clear", id="clear-filters", compact=True)
                with Horizontal(id="files-panel", classes="panel"):
                    yield Select(file_menu_options, prompt="Import…", id="import-menu", compact=True)
                    yield Select(file_menu_options, prompt="Export…", id="export-menu", compact=True)
            with Vertical(id="main-pane"):
                with Horizontal(id="toolbar"):
                    yield Button("Add", id="add", variant="primary", compact=True)
                    yield Button("Edit", id="edit", compact=True)
                    yield Button("Delete", id="delete", variant="error", compact=True)
                    yield Button("Import", id="toolbar-import", compact=True)
                    yield Button("Export", id="toolbar-export", compact=True)
                yield DataTable(id="addresses-table", zebra_stripes=True, cursor_type="row")
        yield Footer()

    def on_mount(self) -> None:
        self.register_theme(DOOSTAN_THEME)
        self.theme = DOOSTAN_THEME.name
        self.query_one("#details").border_title = "Selected"
        self.query_one("#search-panel").border_title = "Search"
        self.query_one("#files-panel").border_title = "Files"

        table = self.query_one("#addresses-table", DataTable)
        table.border_title = "Addresses"
        table.add_columns("Name", "Email", "Birthday", "Phone", "Mobile", "Custom", "ID")
        table.focus()
        self.refresh_table()

    def on_unmount(self) -> None:
        self.service.close()

    def current_filters(self) -> AddressFilters:
        filter_value = self.query_one("#filter-value", Input).value.strip()
        if not filter_value:
            return AddressFilters()

        return AddressFilters(**{self._selected_filter_field(): filter_value})

    def _selected_filter_field(self) -> str:
        selected_value = self.query_one("#filter-field", Select).value
        if isinstance(selected_value, str) and selected_value in FILTER_FIELD_PLACEHOLDERS:
            return selected_value
        return DEFAULT_FILTER_FIELD

    def _sync_filter_placeholder(self) -> None:
        self.query_one("#filter-value", Input).placeholder = FILTER_FIELD_PLACEHOLDERS[self._selected_filter_field()]

    def selected_address(self) -> Address | None:
        if self.selected_address_id is None:
            return None
        return next((item for item in self.addresses if item.id == self.selected_address_id), None)

    def refresh_table(self, preferred_address_id: int | None = None) -> None:
        table = self.query_one("#addresses-table", DataTable)
        self.addresses = self.service.list_addresses(self.current_filters())
        table.clear()

        for item in self.addresses:
            # Text cells keep user data literal; plain str cells would be parsed as markup.
            table.add_row(
                Text(item.name),
                Text(item.email),
                Text(format_birthday(item.birthday)),
                Text(item.phone),
                Text(item.mobile),
                Text(item.custom),
                Text(str(item.id or ""), style="dim"),
                key=str(item.id),
            )

        self.selected_address_id = None
        if self.addresses:
            selected_index = next(
                (index for index, item in enumerate(self.addresses) if item.id == preferred_address_id),
                0,
            )
            self.selected_address_id = self.addresses[selected_index].id
            table.move_cursor(row=selected_index, column=0)

        table.border_subtitle = self._table_summary()
        self.refresh_sidebar()

    def _table_summary(self) -> Content:
        filter_value = self.query_one("#filter-value", Input).value.strip()
        count = len(self.addresses)
        if filter_value:
            field_label = FILTER_FIELD_LABELS[self._selected_filter_field()]
            return Content.assemble(f"{_plural(count, 'match')} · {field_label} contains ", (filter_value, "bold"))
        if count == 0:
            return Content.from_markup("No addresses yet · press [b]a[/b] to add one")
        return Content(_plural(count, "address"))

    def refresh_sidebar(self) -> None:
        details = self.query_one("#details", Static)
        entry = self.selected_address()
        details.update("No address selected." if entry is None else format_address_details(entry))

    def action_focus_search(self) -> None:
        self.query_one("#filter-value", Input).focus()

    def action_refresh(self) -> None:
        self.refresh_table(preferred_address_id=self.selected_address_id)
        self.notify("Addresses refreshed.")

    def action_add_address(self) -> None:
        self.push_screen(AddressFormScreen("Add address"), self._handle_add_result)

    def action_edit_address(self) -> None:
        entry = self.selected_address()
        if entry is None:
            self.notify("Select an address first.", severity="warning")
            return

        self.push_screen(AddressFormScreen("Edit address", entry), self._handle_edit_result)

    def action_delete_address(self) -> None:
        entry = self.selected_address()
        if entry is None:
            self.notify("Select an address first.", severity="warning")
            return

        question = Content.from_markup("Delete [b]$name[/b]?", name=entry.name)
        self.push_screen(ConfirmScreen(question), self._handle_delete_result)

    def action_import_addresses(self) -> None:
        self.open_file_screen("import")

    def action_export_addresses(self) -> None:
        self.open_file_screen("export")

    def open_file_screen(self, action: FileAction, file_format: str | None = None) -> None:
        title = "Import addresses" if action == "import" else "Export current results"
        if file_format is not None:
            title = f"{title} ({file_format.upper()})"

        self.push_screen(
            FileActionScreen(title, self.service.available_formats(), fixed_format=file_format),
            lambda result: self._handle_file_action_result(action, result),
        )

    def on_button_pressed(self, event: Button.Pressed) -> None:
        match event.button.id:
            case "apply-filters":
                self.refresh_table()
            case "clear-filters":
                self.query_one("#filter-field", Select).value = DEFAULT_FILTER_FIELD
                self.query_one("#filter-value", Input).value = ""
                self._sync_filter_placeholder()
                self.refresh_table()
            case "add":
                self.action_add_address()
            case "edit":
                self.action_edit_address()
            case "delete":
                self.action_delete_address()
            case "toolbar-import":
                self.action_import_addresses()
            case "toolbar-export":
                self.action_export_addresses()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "filter-value":
            self.refresh_table()

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id == "filter-field":
            self._sync_filter_placeholder()
            return

        if event.select.id not in {"import-menu", "export-menu"} or event.value is Select.NULL:
            return

        file_format = str(event.value)
        event.select.clear()
        self.open_file_screen("import" if event.select.id == "import-menu" else "export", file_format)

    def on_key(self, event: events.Key) -> None:
        if event.key != "enter":
            return

        table = self.query_one("#addresses-table", DataTable)
        if table.has_focus and self.selected_address() is not None:
            self._open_details_on_row_select = True

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        self.selected_address_id = int(str(event.row_key.value))
        self.refresh_sidebar()

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        self.selected_address_id = int(str(event.row_key.value))
        self.refresh_sidebar()
        if self._open_details_on_row_select:
            self._open_details_on_row_select = False
            entry = self.selected_address()
            if entry is not None:
                self.push_screen(AddressDetailScreen(entry))

    def _notify_error(self, message: str) -> None:
        self.notify(message, severity="error", timeout=8, markup=False)

    def _handle_add_result(self, result: AddressFormData | None) -> None:
        if result is None:
            return

        try:
            entry = self.service.add_address(
                name=result.name,
                email=result.email,
                birthday=result.birthday,
                address=result.address,
                phone=result.phone,
                mobile=result.mobile,
                custom=result.custom,
                notes=result.notes,
            )
        except ValueError as error:
            self._notify_error(str(error))
            return

        self.refresh_table(preferred_address_id=entry.id)
        self.notify(f"Added '{entry.name}'.", markup=False)

    def _handle_edit_result(self, result: AddressFormData | None) -> None:
        entry = self.selected_address()
        if result is None or entry is None or entry.id is None:
            return

        try:
            updated = self.service.update_address(
                entry.id,
                name=result.name,
                email=result.email,
                birthday=result.birthday,
                address=result.address,
                phone=result.phone,
                mobile=result.mobile,
                custom=result.custom,
                notes=result.notes,
            )
        except ValueError as error:
            self._notify_error(str(error))
            return

        self.refresh_table(preferred_address_id=updated.id)
        self.notify(f"Updated '{updated.name}'.", markup=False)

    def _handle_delete_result(self, confirmed: bool | None) -> None:
        entry = self.selected_address()
        if not confirmed or entry is None or entry.id is None:
            return

        self.service.delete_address(entry.id)
        self.refresh_table()
        self.notify(f"Deleted '{entry.name}'.", markup=False)

    def _handle_file_action_result(self, action: FileAction, result: FileActionData | None) -> None:
        if result is None:
            return

        path = Path(result.path).expanduser()
        pending_message = "Scanning file…" if action == "import" else "Collecting current results…"
        title = f"{action.title()}ing {result.file_format.upper()} addresses"
        screen = FileTransferProgressScreen(title=title, subtitle=str(path), pending_message=pending_message)

        self._file_action_screen = screen
        self.push_screen(screen)

        if action == "import":
            self._file_action_worker = self._run_import_job(path, result.file_format, screen)
            return

        self._file_action_worker = self._run_export_job(path, result.file_format, self.current_filters(), screen)

    def _make_progress_callback(
        self,
        screen: FileTransferProgressScreen,
    ) -> ProgressCallback:
        last_bucket = -1

        def callback(completed: int, total: int | None) -> None:
            nonlocal last_bucket

            if total not in {None, 0}:
                bucket = int((completed * 100) / total)
                if bucket == last_bucket and completed not in {0, total}:
                    return
                last_bucket = bucket

            self.call_from_thread(screen.update_progress, completed, total)

        return callback

    @work(thread=True, group="file-actions", exit_on_error=False)
    def _run_import_job(
        self,
        path: Path,
        file_format: str,
        screen: FileTransferProgressScreen,
    ) -> FileActionOutcome:
        progress_callback = self._make_progress_callback(screen)
        progress_callback(0, None)
        self.service.import_addresses(
            path=path,
            file_format=file_format,
            progress_callback=progress_callback,
        )
        return FileActionOutcome(action="import", path=path)

    @work(thread=True, group="file-actions", exit_on_error=False)
    def _run_export_job(
        self,
        path: Path,
        file_format: str,
        filters: AddressFilters,
        screen: FileTransferProgressScreen,
    ) -> FileActionOutcome:
        progress_callback = self._make_progress_callback(screen)
        progress_callback(0, None)
        self.service.export_addresses(
            path=path,
            file_format=file_format,
            filters=filters,
            progress_callback=progress_callback,
        )
        return FileActionOutcome(action="export", path=path)

    def on_worker_state_changed(self, event: Worker.StateChanged) -> None:
        if event.worker is not self._file_action_worker:
            return

        if event.state not in {WorkerState.SUCCESS, WorkerState.ERROR, WorkerState.CANCELLED}:
            return

        screen = self._file_action_screen
        self._file_action_worker = None
        self._file_action_screen = None

        if screen is not None and screen.is_mounted:
            screen.dismiss(None)

        if event.state == WorkerState.SUCCESS:
            outcome = event.worker.result
            if outcome is None:
                return
            self._handle_file_action_success(outcome)
            return

        error = event.worker.error
        self._notify_error(str(error) if error else "The file action did not finish.")

    def _handle_file_action_success(self, outcome: FileActionOutcome) -> None:
        if outcome.action == "import":
            self.refresh_table()
            self.notify(f"Imported addresses from {outcome.path}.", markup=False)
            return

        self.notify(f"Exported addresses to {outcome.path}.", markup=False)
