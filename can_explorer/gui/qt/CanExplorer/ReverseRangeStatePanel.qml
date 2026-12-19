import QtQuick 2.15
import QtQuick.Controls 2.15
import QtQuick.Layouts 1.15
import CanExplorer 1.0

// Range state (SavvyCAN's Range State window): every field of the chosen lengths, byte orders and signedness whose
// value moves smoothly through a range, like a speed, a distance or a temperature.
ColumnLayout {
    id: root
    required property var tools
    readonly property var rangeState: tools.range_state

    signal fieldUsed()
    signal plotted()
    signal message(string text)

    spacing: 8

    RowLayout {
        spacing: 8
        Layout.fillWidth: true

        Label { text: qsTr("Length") }
        SpinBox {
            id: minLengthBox
            from: 1
            to: 32
            value: 8
            editable: true
            Layout.preferredWidth: 100
            ToolTip.visible: hovered
            ToolTip.text: qsTr("Shortest field to try, in bits")
        }
        Label { text: qsTr("to") }
        SpinBox {
            id: maxLengthBox
            from: 1
            to: 32
            value: 16
            editable: true
            Layout.preferredWidth: 100
            ToolTip.visible: hovered
            ToolTip.text: qsTr("Longest field to try, in bits")
        }
        Label { text: qsTr("Step") }
        SpinBox {
            id: granularityBox
            from: 1
            to: 32
            value: 1
            editable: true
            Layout.preferredWidth: 90
            ToolTip.visible: hovered
            ToolTip.text: qsTr("Step of the start bit and of the length (SavvyCAN's granularity); 8 tries whole bytes only")
        }
        ComboBox {
            id: orderBox
            model: [qsTr("Intel and Motorola"), qsTr("Intel"), qsTr("Motorola")]
            Layout.preferredWidth: 170
        }
        ComboBox {
            id: signBox
            model: [qsTr("Unsigned and signed"), qsTr("Unsigned"), qsTr("Signed")]
            Layout.preferredWidth: 180
        }
        Item { Layout.fillWidth: true }
    }

    RowLayout {
        spacing: 8
        Layout.fillWidth: true

        Label { text: qsTr("Sensitivity") }
        Slider {
            id: sensitivitySlider
            from: 10
            to: 250
            stepSize: 1
            value: 100
            Layout.preferredWidth: 200
            ToolTip.visible: hovered
            ToolTip.text: qsTr("Low: also fields spanning little of their range and moving roughly; high: only wide, very smooth ones")
        }
        Label {
            text: Math.round(sensitivitySlider.value)
            font.family: "monospace"
            Layout.preferredWidth: 30
        }
        CheckBox {
            id: selectedOnly
            text: qsTr("Selected identifier only")
            enabled: root.tools.selected !== ""
        }
        CheckBox {
            id: distinctBox
            text: qsTr("Best field per bits")
            checked: true
            ToolTip.visible: hovered
            ToolTip.text: qsTr("Hide shifted and shorter copies of a field already listed (SavvyCAN lists them all)")
        }
        Button {
            text: qsTr("Find range signals")
            highlighted: true
            enabled: !root.rangeState.running
            onClicked: root.rangeState.find(selectedOnly.checked && selectedOnly.enabled, minLengthBox.value,
                                            maxLengthBox.value, granularityBox.value, orderBox.currentIndex,
                                            signBox.currentIndex, Math.round(sensitivitySlider.value),
                                            distinctBox.checked)
        }
        BusyIndicator {
            running: root.rangeState.running
            visible: running
            Layout.preferredHeight: 28
            Layout.preferredWidth: 28
        }
        Item { Layout.fillWidth: true }
    }

    Label {
        text: root.rangeState.status || qsTr("Tries every field of the chosen lengths and lists those whose value moves smoothly through a good part of its range: speeds, distances, temperatures, positions. Drive or move what you are looking for while recording, then search.")
        color: Theme.muted
        wrapMode: Text.Wrap
        Layout.fillWidth: true
        Layout.maximumWidth: Infinity
    }

    ReverseResults {
        rows: root.rangeState.results
        columns: [
            { title: qsTr("ID"), role: "id", width: 70, mono: true },
            { title: qsTr("Field"), role: "key", width: 150, mono: true },
            { title: qsTr("Order"), role: "order", width: 80 },
            { title: qsTr("Sign"), role: "sign", width: 80 },
            { title: qsTr("Raw range"), role: "range", width: 150, mono: true },
            { title: qsTr("Jumps"), role: "jumps", width: 60, mono: true },
            { title: qsTr("Roughness"), role: "smoothness", width: 90, mono: true },
            { title: qsTr("Frames"), role: "frames", width: 0, mono: true },
        ]
        emptyText: qsTr("Fields whose value moves smoothly through a range are listed here, longest first. Plot one to see it, or use it to label it in the database.")
        Layout.fillWidth: true
        Layout.fillHeight: true
        onUseRow: index => {
            root.rangeState.use(index)
            root.fieldUsed()
        }
        onPlotRow: index => {
            const error = root.rangeState.plot(index)
            if (error)
                root.message(error)
            else
                root.plotted()
        }
    }
}
