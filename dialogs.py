"""Native macOS dialogs for menubar_app.py that rumps doesn't provide."""
from pathlib import Path

import objc
from AppKit import (
    NSAlert, NSApplication, NSApplicationActivationPolicyAccessory, NSBezierPath, NSColor, NSDragOperationCopy, NSDragOperationNone,
    NSImage,
    NSMenu, NSMenuItem, NSOpenPanel, NSPasteboardTypeFileURL, NSTextAlignmentCenter,
    NSTextField, NSView,
)
from Foundation import NSURL, NSMakeRect

FIRST_BUTTON = 1000  # NSAlert returns 1000, 1001, 1002 for buttons in the order added
WIDTH = 380
ICON_PATH = Path(__file__).resolve().parent / "icon.png"


def bring_to_front():
    # Without this, dialogs from a menu-bar script can open behind other windows
    # or refuse keyboard input, depending on how Python was installed.
    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)
    app.activateIgnoringOtherApps_(True)


def install_edit_menu():
    """Menu-bar scripts have no Edit menu, so Cmd+C / Cmd+V do nothing without this."""
    main, holder, edit = NSMenu.alloc().init(), NSMenuItem.alloc().init(), NSMenu.alloc().initWithTitle_("Edit")
    for title, action, key in (("Cut", "cut:", "x"), ("Copy", "copy:", "c"),
                               ("Paste", "paste:", "v"), ("Select All", "selectAll:", "a")):
        edit.addItemWithTitle_action_keyEquivalent_(title, action, key)
    holder.setSubmenu_(edit)
    main.addItem_(holder)
    NSApplication.sharedApplication().setMainMenu_(main)


def make_alert(title, message, buttons):
    alert = NSAlert.alloc().init()
    icon = NSImage.alloc().initWithContentsOfFile_(str(ICON_PATH))
    if icon:  # otherwise macOS shows the Python rocket
        alert.setIcon_(icon)
    alert.setMessageText_(title)
    alert.setInformativeText_(message)
    for button in buttons:
        alert.addButtonWithTitle_(button)
    return alert


def choose(title, message, buttons):
    """Show buttons and return the label of the one clicked."""
    bring_to_front()
    return buttons[make_alert(title, message, buttons).runModal() - FIRST_BUTTON]


def text_alert(title, message, default=""):
    """Build a one-line text dialog with the cursor already in the box."""
    alert = make_alert(title, message, ["Next", "Cancel"])
    field = NSTextField.alloc().initWithFrame_(NSMakeRect(0, 0, WIDTH, 24))
    field.setStringValue_(default)
    field.cell().setScrollable_(True)
    alert.setAccessoryView_(field)
    alert.window().setInitialFirstResponder_(field)
    return alert, field


def ask_text(title, message, default=""):
    """Return what was typed, or None if cancelled."""
    bring_to_front()
    alert, field = text_alert(title, message, default)
    if alert.runModal() != FIRST_BUTTON:
        return None
    return str(field.stringValue()).strip()


def dropped_path(sender):
    urls = sender.draggingPasteboard().readObjectsForClasses_options_([NSURL], None)
    return str(urls[0].path()) if urls and urls[0].isFileURL() else None


class DropZone(NSView):
    """A box you can drag a folder onto; its path is put into `field`."""

    def initWithFrame_field_(self, frame, field):
        self = objc.super(DropZone, self).initWithFrame_(frame)
        if self is None:
            return None
        self.field = field
        self.label = NSTextField.labelWithString_("⬇  Drag and drop a folder here")
        self.label.setAlignment_(NSTextAlignmentCenter)
        self.label.setTextColor_(NSColor.secondaryLabelColor())
        self.label.setFrame_(NSMakeRect(0, frame.size.height / 2 - 10, frame.size.width, 20))
        self.label.unregisterDraggedTypes()
        self.addSubview_(self.label)
        self.registerForDraggedTypes_([NSPasteboardTypeFileURL])
        return self

    def drawRect_(self, rect):
        outline = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
            NSMakeRect(1, 1, self.bounds().size.width - 2, self.bounds().size.height - 2), 8, 8)
        outline.setLineDash_count_phase_([6.0, 4.0], 2, 0.0)
        outline.setLineWidth_(1.5)
        NSColor.secondaryLabelColor().setStroke()
        outline.stroke()

    def draggingEntered_(self, sender):
        return NSDragOperationCopy if dropped_path(sender) else NSDragOperationNone

    def performDragOperation_(self, sender):
        path = dropped_path(sender)
        if not path:
            return False
        self.field.setStringValue_(path)
        return True


def folder_alert(title, start="", message=None, confirm="Use this folder"):
    """Build the 'which folder?' dialog. Returns (alert, path field, drop zone)."""
    message = message or "Type or paste the folder's path, drag the folder onto the box, or click Browse."
    alert = make_alert(title, message, [confirm, "Browse…", "Cancel"])
    view = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, WIDTH, 130))
    field = NSTextField.alloc().initWithFrame_(NSMakeRect(0, 104, WIDTH, 24))
    field.setPlaceholderString_("Folder path")
    field.setStringValue_(start)
    field.cell().setScrollable_(True)
    zone = DropZone.alloc().initWithFrame_field_(NSMakeRect(0, 0, WIDTH, 92), field)
    view.addSubview_(field)
    view.addSubview_(zone)
    alert.setAccessoryView_(view)
    alert.window().setInitialFirstResponder_(field)
    return alert, field, zone


def pick_directory(message, button):
    """The standard macOS folder browser. Returns a path, or None if cancelled."""
    bring_to_front()
    panel = NSOpenPanel.openPanel()
    panel.setCanChooseFiles_(False)
    panel.setCanChooseDirectories_(True)
    panel.setCanCreateDirectories_(True)
    panel.setMessage_(message)
    panel.setPrompt_(button)
    return str(panel.URL().path()) if panel.runModal() == 1 else None


def ask_folder(title, message=None, confirm="Use this folder"):
    """Ask for an existing folder. Returns the path as entered, or None if cancelled."""
    typed = ""
    while True:
        bring_to_front()
        alert, field, _ = folder_alert(title, typed, message, confirm)
        clicked = alert.runModal() - FIRST_BUTTON
        typed = str(field.stringValue()).strip()
        if clicked == 2:
            return None
        if clicked == 1:
            picked = pick_directory(title, confirm)
            if picked:
                return picked
        elif typed:
            return typed
