#include <QFile>
#include <QGuiApplication>
#include <QJsonDocument>
#include <QJsonObject>
#include <QProcess>
#include <QQmlApplicationEngine>
#include <QQmlContext>
#include <QStandardPaths>
#include <QFileInfo>
#include <QThread>

class Launcher : public QObject {
    Q_OBJECT
    Q_PROPERTY(QVariantMap devices READ devices NOTIFY inventoryChanged)
    Q_PROPERTY(QString status READ status NOTIFY changed)
    Q_PROPERTY(bool loading READ loading NOTIFY changed)
    Q_PROPERTY(int cpuCount READ cpuCount CONSTANT)
    QProcess scan;
    QVariantMap inventory;
    QString message;
    QString cli() const {
        QString adjacent = QCoreApplication::applicationDirPath() + "/dual-run";
        if (QFileInfo(adjacent).isExecutable()) return adjacent;
        return QStandardPaths::findExecutable("dual-run");
    }
public:
    Launcher() {
        connect(&scan, &QProcess::stateChanged, this, &Launcher::changed);
        connect(&scan, &QProcess::errorOccurred, this, [this] {
            message = scan.errorString(); emit changed();
        });
        connect(&scan, &QProcess::finished, this, [this](int code, QProcess::ExitStatus exit) {
            auto doc = QJsonDocument::fromJson(scan.readAllStandardOutput());
            if (!code && exit == QProcess::NormalExit && doc.isObject()) {
                inventory = doc.object().toVariantMap(); message.clear();
            } else {
                inventory.clear();
                message = QString::fromUtf8(scan.readAllStandardError()).trimmed();
                if (message.isEmpty()) message = "Device discovery failed.";
            }
            emit inventoryChanged(); emit changed();
        });
    }
    QVariantMap devices() const { return inventory; }
    QString status() const { return message; }
    bool loading() const { return scan.state() != QProcess::NotRunning; }
    int cpuCount() const { return qMax(4, QThread::idealThreadCount()); }
    Q_INVOKABLE void refresh() {
        if (loading()) return;
        inventory.clear(); message.clear(); emit inventoryChanged(); emit changed();
        scan.start(cli(), {"devices"});
    }
    Q_INVOKABLE void launch(const QStringList &args, const QString &usb, const QString &diskseq) {
        if (loading() || inventory.isEmpty()) return;
        if (!usb.isEmpty()) {
            QFile seq("/sys/class/block/" + QFileInfo(usb).fileName() + "/diskseq");
            if (!seq.open(QIODevice::ReadOnly) || QString::fromLatin1(seq.readAll()).trimmed() != diskseq) {
                message = "USB disk changed. Refresh devices and select it again."; emit changed(); return;
            }
        }
        // The fixed shell fragment only keeps failures visible. User values remain separate argv elements.
        QStringList terminalArgs = {"--", "/bin/sh", "-c",
            "\"$@\"; rc=$?; if [ \"$rc\" -ne 0 ]; then printf '\\nPress Enter to close. '; read -r answer; fi; exit \"$rc\"",
            "dual-run", cli()};
        terminalArgs.append(args);
        message = QProcess::startDetached("xdg-terminal-exec", terminalArgs)
            ? "Launch sent to terminal. Follow boot and shutdown there."
            : "Could not open a terminal. Check xdg-terminal-exec and your terminal configuration.";
        emit changed();
    }
signals:
    void inventoryChanged();
    void changed();
};

int main(int argc, char **argv) {
    QGuiApplication app(argc, argv);
    app.setDesktopFileName("dual-run");
    app.setApplicationName("Dual Run");
    Launcher launcher;
    QQmlApplicationEngine engine;
    engine.rootContext()->setContextProperty("backend", &launcher);
    engine.load(QUrl("qrc:/Main.qml"));
    if (engine.rootObjects().isEmpty()) return 1;
    return app.exec();
}
#include "main.moc"
