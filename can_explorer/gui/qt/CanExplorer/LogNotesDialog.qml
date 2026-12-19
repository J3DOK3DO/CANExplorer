import QtQuick 2.15
import QtQuick.Controls 2.15
import QtQuick.Layouts 1.15
import CanExplorer 1.0

// Log notes (SavvyCAN's format): what the log is for, how it was captured and what was seen. Saved with the next
// export of the trace, together with the bookmarks in the exported span as markers. A replayed log's notes are
// read when it is opened; their markers become bookmarks as the frames arrive.
Dialog {
    id: dialog
    required property var connection
    readonly property var notes: connection ? connection.log_notes : ({})
    readonly property var textFields: [
        { key: "system", label: qsTr("System"), hint: qsTr("Vehicle or system under test") },
        { key: "setup", label: qsTr("Setup"), hint: qsTr("How the logger was connected") },
        { key: "scenario", label: qsTr("Scenario"), hint: qsTr("Steps or flows the log should capture") },
        { key: "observations", label: qsTr("Observations"), hint: qsTr("What was seen, known issues") }
    ]

    title: qsTr("Log notes")
    modal: true
    anchors.centerIn: Overlay.overlay
    width: Math.min(640, Overlay.overlay.width - 48)
    height: Math.min(720, Overlay.overlay.height - 48)
    standardButtons: Dialog.Save | Dialog.Cancel

    onAboutToShow: {
        titleField.text = notes.title || ""
        authorField.text = notes.author || ""
        tagsField.text = notes.tags || ""
        for (let i = 0; i < textAreas.count; ++i)
            textAreas.itemAt(i).text = notes[textFields[i].key] || ""
    }

    onAccepted: {
        const fields = { title: titleField.text, author: authorField.text, tags: tagsField.text }
        for (let i = 0; i < textAreas.count; ++i)
            fields[textFields[i].key] = textAreas.itemAt(i).text
        dialog.connection.set_log_notes(fields)
    }

    ScrollView {
        id: scroll
        anchors.fill: parent
        clip: true
        contentWidth: availableWidth

        ColumnLayout {
            width: scroll.availableWidth
            spacing: 8

            Label {
                text: dialog.notes.log_file
                    ? qsTr("Read from %1%2.").arg(dialog.notes.log_file).arg(dialog.notes.saved ? qsTr(", saved %1").arg(dialog.notes.saved) : "")
                    : qsTr("Saved with the next export of the trace, as SavvyCAN log notes: inside a SavvyCAN CSV log, "
                           + "else in a .notes.md file next to the log. Bookmarks in the exported span become markers.")
                wrapMode: Text.Wrap
                color: Theme.muted
                Layout.fillWidth: true
            }

            GridLayout {
                columns: 2
                columnSpacing: 8
                Layout.fillWidth: true

                Label { text: qsTr("Title") }
                TextField { id: titleField; objectName: "logNotesTitle"; Layout.fillWidth: true }
                Label { text: qsTr("Author") }
                TextField { id: authorField; Layout.fillWidth: true }
                Label { text: qsTr("Tags") }
                TextField {
                    id: tagsField
                    Layout.fillWidth: true
                    placeholderText: qsTr("Comma-separated, e.g. highway, radar, ACC")
                }
            }

            Repeater {
                id: textAreas
                model: dialog.textFields
                ColumnLayout {
                    required property var modelData
                    property alias text: area.text
                    spacing: 2
                    Layout.fillWidth: true

                    Label { text: modelData.label }
                    TextArea {
                        id: area
                        placeholderText: modelData.hint
                        wrapMode: TextArea.Wrap
                        Layout.fillWidth: true
                        Layout.preferredHeight: Math.max(64, implicitHeight)
                    }
                }
            }

            Label {
                visible: (dialog.notes.markers || []).length > 0
                text: qsTr("Markers of the log (%1 not reached yet by the replay)").arg(dialog.notes.pending_markers || 0)
                font.bold: true
            }
            Repeater {
                model: dialog.notes.markers || []
                Label {
                    required property var modelData
                    text: modelData.time + " s  " + modelData.text
                    font.family: "monospace"
                    elide: Text.ElideRight
                    Layout.fillWidth: true
                }
            }
        }
    }
}
