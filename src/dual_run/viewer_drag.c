/* GTK 3 extension loaded only by the opt-in QEMU display process. */
#include <gtk/gtk.h>
#include <glib/gstdio.h>

static const gchar *dir;
static gchar *press_path, *gesture, *uri;
static GdkEvent *press;
static GtkWidget *origin;

static void clear_press(void) {
    g_unlink(press_path);
    g_clear_pointer(&gesture, g_free);
    g_clear_pointer(&press, gdk_event_free);
    g_clear_object(&origin);
}

static void supply(GtkWidget *widget, GdkDragContext *context, GtkSelectionData *data,
                   guint info, guint time, gpointer unused) {
    gchar *uris[] = {uri, NULL};
    if (uri) gtk_selection_data_set_uris(data, uris);
}

static void ended(GtkWidget *widget, GdkDragContext *context, gpointer unused) {
    g_clear_pointer(&uri, g_free);
}

static gboolean observe(GSignalInvocationHint *hint, guint count, const GValue *args, gpointer unused) {
    GtkWidget *widget = g_value_get_object(args);
    GdkEvent *event = g_value_get_boxed(args + 1);
    if (!event || !dir) return TRUE;
    if (event->type == GDK_BUTTON_RELEASE && event->button.button == 1 && press)
        clear_press();
    if (!GTK_IS_DRAWING_AREA(widget) && !GTK_IS_GL_AREA(widget)) return TRUE;
    if (event->type == GDK_BUTTON_PRESS && event->button.button == 1 && !uri) {
        clear_press();
        origin = g_object_ref(widget);
        press = gdk_event_copy(event);
        gesture = g_uuid_string_random();
        g_file_set_contents(press_path, gesture, -1, NULL);
        if (!g_object_get_data(G_OBJECT(widget), "dual-run-drag")) {
            g_signal_connect(widget, "drag-data-get", G_CALLBACK(supply), NULL);
            g_signal_connect(widget, "drag-end", G_CALLBACK(ended), NULL);
            g_object_set_data(G_OBJECT(widget), "dual-run-drag", GINT_TO_POINTER(1));
        }
    }
    return TRUE;
}

static gboolean poll_offer(gpointer unused) {
    if (!press || uri) return TRUE;
    if (!gtk_widget_get_realized(origin)) {
        clear_press();
        return TRUE;
    }
    gchar *folder = g_build_filename(dir, gesture, NULL);
    GDir *files = g_dir_open(folder, 0, NULL);
    if (files) {
        const gchar *name = g_dir_read_name(files);
        if (name) {
            gchar *file = g_build_filename(folder, name, NULL);
            uri = g_filename_to_uri(file, NULL, NULL);
            g_free(file);
        }
        g_dir_close(files);
    }
    g_free(folder);
    if (!uri) return TRUE;
    GtkTargetEntry entry = {"text/uri-list", 0, 0};
    GtkTargetList *targets = gtk_target_list_new(&entry, 1);
    GtkWidget *widget = g_object_ref(origin);
    GdkEvent *release = gdk_event_copy(press);
    release->type = GDK_BUTTON_RELEASE;
    release->button.state |= GDK_BUTTON1_MASK;
    GdkDragContext *ctx = gtk_drag_begin_with_coordinates(widget, targets, GDK_ACTION_COPY,
                                                           1, press, -1, -1);
    clear_press();
    if (ctx) {
        /* Release Explorer's button via QEMU's handler only. Feeding a synthetic
         * release back through GTK can end the compositor drag we just started. */
        gboolean handled = FALSE;
        g_signal_emit_by_name(widget, "button-release-event", release, &handled);
        gtk_drag_set_icon_name(ctx, "text-x-generic", 0, 0);
        g_printerr("Dual-run: native file drag started.\n");
    } else {
        g_clear_pointer(&uri, g_free);
        g_printerr("Dual-run: could not start the file drag. Release and retry.\n");
    }
    gdk_event_free(release);
    gtk_target_list_unref(targets);
    g_object_unref(widget);
    return TRUE;
}

G_MODULE_EXPORT void gtk_module_init(gint *argc, gchar ***argv) {
    dir = g_getenv("DUAL_RUN_DRAG_DIR");
    if (!dir) return;
    press_path = g_build_filename(dir, "press", NULL);
    g_type_class_ref(GTK_TYPE_WIDGET);
    guint id = g_signal_lookup("event", GTK_TYPE_WIDGET);
    g_signal_add_emission_hook(id, 0, observe, NULL, NULL);
    g_timeout_add(20, poll_offer, NULL);
}
