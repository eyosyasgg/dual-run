import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ApplicationWindow {
    id: root
    width: 760; height: 720
    minimumWidth: 480; minimumHeight: 540
    visible: true
    title: "Dual Run"
    Component.onCompleted: backend.refresh()

    component Picker: ComboBox {
        property string group
        property string first: "Automatic"
        property var choice: currentIndex > 0 ? model[currentIndex] : ({})
        property string value: choice && choice.value || ""
        model: [{label: first, value: ""}].concat(backend.devices[group] || [])
        textRole: "label"
        Layout.fillWidth: true
        onModelChanged: currentIndex = 0
    }
    component Field: TextField { Layout.fillWidth: true; placeholderText: "Automatic"; selectByMouse: true }
    component Grid: GridLayout {
        columns: 2; rowSpacing: 12; columnSpacing: 20
        Layout.fillWidth: true; Layout.alignment: Qt.AlignTop
    }
    readonly property string issue: {
        if (gpu.choice && gpu.choice.reason) return gpu.choice.reason
        if (data.value && data.value === win.value) return "Choose a data volume separate from Windows."
        if (win.value && esp.value && win.choice.disk !== esp.choice.disk) return "Windows and EFI must share a disk."
        if (usb.value && [win.choice.disk, esp.choice.disk, data.choice.disk].includes(usb.value))
            return "Choose a USB disk separate from the selected partitions."
        if (Boolean(code.text.trim()) !== Boolean(vars.text.trim())) return "Supply both OVMF files."
        if (res.text && !res.acceptableInput) return "Use a resolution such as 1920x1080 (maximum 4096 per axis)."
        return ""
    }
    readonly property var args: {
        let a = ["launch"]
        if (writes.currentIndex === 1) a.push("--overlay")
        if (net.checked) a.push("--network")
        if (bg.checked) a.push("--background")
        if (full.checked) a.push("--fullscreen")
        if (drag.checked) a.push("--drag-out")
        for (let [flag, value] of [["--windows", win.value], ["--efi", esp.value],
            ["--attach-volume", data.value], ["--gpu", gpu.value], ["--usb", usb.value],
            ["--cpus", cpu.value], ["--memory", mem.value], ["--resolution", res.text.trim()],
            ["--runtime", runtime.text.trim()], ["--scratch", scratch.text.trim()],
            ["--ovmf-code", code.text.trim()], ["--ovmf-vars", vars.text.trim()]]) {
            if (value) a.push(flag, String(value))
        }
        return a
    }
    component Count: SpinBox {
        from: 0; value: 0; editable: true
        textFromValue: (n, locale) => n === 0 ? "Auto" : String(n)
        valueFromText: (s, locale) => Number(s) || 0
        Layout.preferredWidth: 160
    }

    ColumnLayout {
        anchors.fill: parent; anchors.margins: 24; spacing: 14
        RowLayout {
            Layout.fillWidth: true
            Label { text: "Windows session"; font.pixelSize: 30; font.bold: true; Layout.fillWidth: true }
            Button { text: "Refresh devices"; onClicked: backend.refresh(); enabled: !backend.loading }
        }
        TabBar {
            id: tabs; Layout.fillWidth: true
            TabButton { text: "Session" }
            TabButton { text: "Devices" }
            TabButton { text: "Advanced" }
        }
        StackLayout {
            currentIndex: tabs.currentIndex; Layout.fillWidth: true; Layout.fillHeight: true
            ColumnLayout {
                spacing: 12
                Grid {
                    Label { text: "Windows storage" }
                    ComboBox { id: writes; Layout.fillWidth: true; model: ["Persistent · save changes", "Disposable overlay"] }
                    Label { text: "Virtual CPUs" }
                    Count { id: cpu; to: backend.cpuCount }
                    Label { text: "Memory (GiB)" }
                    Count { id: mem; to: 1024 }
                    Label { text: "Display resolution" }
                    Field {
                        id: res; placeholderText: "Host display"
                        validator: RegularExpressionValidator { regularExpression: /[1-9][0-9]{0,3}[xX][1-9][0-9]{0,3}/ }
                    }
                }
                Flow {
                    Layout.fillWidth: true; Layout.preferredHeight: childrenRect.height; spacing: 8
                    CheckBox { id: net; text: "Internet access" }
                    CheckBox { id: bg; text: "Background scheduling" }
                    CheckBox { id: full; text: "Full screen" }
                }
                CheckBox { id: drag; text: "Drag files from Windows to Linux" }
                Label {
                    visible: drag.checked; Layout.fillWidth: true; wrapMode: Text.Wrap
                    text: "In Windows, open This PC → DUALRUN → Transfer.exe. Drag a file onto its window, keep holding, then drop it in a Linux folder."
                }
                Item { Layout.fillHeight: true }
            }
            ColumnLayout {
                Grid {
                    Label { text: "Windows partition" } Picker { id: win; group: "windows" }
                    Label { text: "EFI partition" } Picker { id: esp; group: "efi" }
                    Label { text: "Data volume" } Picker { id: data; group: "data"; first: "None" }
                    Label { text: "Graphics device" } Picker { id: gpu; group: "gpu"; first: "Emulated display" }
                    Label { text: "USB disk" } Picker { id: usb; group: "usb"; first: "None" }
                }
                Label {
                    visible: data.value || usb.value; Layout.fillWidth: true; wrapMode: Text.Wrap
                    text: "Attached storage is writable by Windows, including in overlay mode."
                }
                Item { Layout.fillHeight: true }
            }
            ColumnLayout {
                Grid {
                    Label { text: "Runtime directory" } Field { id: runtime }
                    Label { text: "Scratch directory" } Field { id: scratch }
                    Label { text: "OVMF code file" } Field { id: code }
                    Label { text: "OVMF variables file" } Field { id: vars }
                }
                Item { Layout.fillHeight: true }
            }
        }
        Label { text: "Launch command"; font.bold: true }
        ScrollView {
            Layout.fillWidth: true; Layout.preferredHeight: 78; clip: true
            TextArea {
                readOnly: true; selectByMouse: true; wrapMode: TextEdit.WrapAnywhere; font.family: "monospace"
                text: ["dual-run"].concat(root.args).map(s => /^[A-Za-z0-9_./:=+-]+$/.test(s) ? s : "'" + s.replace(/'/g, "'\\''") + "'").join(" ")
            }
        }
        RowLayout {
            Layout.fillWidth: true
            Label { Layout.fillWidth: true; wrapMode: Text.Wrap; text: root.issue || (backend.loading ? "Reading devices…" : backend.status) }
            Button {
                text: "Launch Windows"; highlighted: true
                enabled: !backend.loading && Object.keys(backend.devices).length > 0 && root.issue === ""
                onClicked: backend.launch(root.args, usb.value, usb.choice.diskseq || "")
            }
        }
    }
}
