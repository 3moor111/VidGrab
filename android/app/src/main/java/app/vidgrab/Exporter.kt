package app.vidgrab

import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.media.MediaScannerConnection
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.provider.DocumentsContract
import android.provider.MediaStore
import android.webkit.MimeTypeMap
import androidx.core.content.FileProvider
import androidx.documentfile.provider.DocumentFile
import java.io.File

/**
 * The engine writes into the app's private folder; finished files are moved from there into
 * the user's download folder: Download/VidGrab by default (no permission needed), or a folder
 * the user picked with the system picker.
 */
object Exporter {
    fun mime(name: String): String =
        MimeTypeMap.getSingleton().getMimeTypeFromExtension(name.substringAfterLast('.', "").lowercase())
            ?: "application/octet-stream"

    /** What [exportAll] did: what it saved, and what it could not save. */
    data class Exported(val saved: List<Pair<Uri, String>>, val failed: List<String>) {
        val clean: Boolean get() = failed.isEmpty()
    }

    /**
     * Saves every finished file in [dir]; returns each saved file's uri and the name it got there.
     *
     * A file that fails to save is NOT deleted and the task folder is NOT wiped: it is the only
     * copy of something the user waited for, and the save can be retried from it. This used to
     * be `mapNotNull { runCatching { export(...) }.getOrNull() }` followed by an unconditional
     * deleteRecursively(), so a failed file disappeared with the folder while the row said the
     * download had finished.
     */
    fun exportAll(ctx: Context, dir: File, settings: Settings): Exported {
        val files = dir.walkTopDown().filter { it.isFile && !it.name.endsWith(".part") && !it.name.endsWith(".ytdl") }
            .sortedBy { it.name }.toList()
        val saved = ArrayList<Pair<Uri, String>>()
        val failed = ArrayList<String>()
        for (f in files) {
            try {
                val uri = export(ctx, f, settings)       // export() deletes the source once it is saved
                saved += uri to displayName(ctx, uri, f.name)
            } catch (t: Throwable) {
                failed += f.name
                android.util.Log.w("VidGrab", "couldn't save ${f.name}", t)
            }
        }
        if (failed.isEmpty()) dir.deleteRecursively()    // nothing left worth keeping
        return Exported(saved, failed)
    }

    /** The name a saved file really got ("Song (1).mp3" when "Song.mp3" was taken). */
    fun displayName(ctx: Context, uri: Uri, fallback: String): String = runCatching {
        ctx.contentResolver.query(uri, arrayOf(android.provider.OpenableColumns.DISPLAY_NAME), null, null, null)?.use { c ->
            if (c.moveToFirst()) c.getString(0) else null
        }
    }.getOrNull() ?: uri.lastPathSegment?.substringAfterLast('/')?.takeIf { '.' in it } ?: fallback

    fun export(ctx: Context, file: File, settings: Settings): Uri {
        val name = file.name
        val mime = mime(name)
        if (settings.downloadTree.isNotEmpty()) {
            val tree = DocumentFile.fromTreeUri(ctx, Uri.parse(settings.downloadTree))
            if (tree != null && tree.canWrite()) {
                val doc = tree.createFile(mime, uniqueName(tree, name))
                    ?: error(tr("Couldn't create {name} in the download folder", "name" to name))
                ctx.contentResolver.openOutputStream(doc.uri)!!.use { o -> file.inputStream().use { it.copyTo(o) } }
                file.delete()
                return doc.uri
            }
        }
        if (Build.VERSION.SDK_INT >= 29) {
            val values = ContentValues().apply {
                put(MediaStore.Downloads.DISPLAY_NAME, name)
                put(MediaStore.Downloads.MIME_TYPE, mime)
                put(MediaStore.Downloads.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS + "/VidGrab")
                put(MediaStore.Downloads.IS_PENDING, 1)
            }
            val resolver = ctx.contentResolver
            val uri = resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values)
                ?: error(tr("Couldn't save {name} to Downloads", "name" to name))
            resolver.openOutputStream(uri)!!.use { o -> file.inputStream().use { it.copyTo(o) } }
            values.clear()
            values.put(MediaStore.Downloads.IS_PENDING, 0)
            resolver.update(uri, values, null, null)
            file.delete()
            return uri
        }
        @Suppress("DEPRECATION")
        val folder = File(Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS), "VidGrab")
        folder.mkdirs()
        var target = File(folder, name)
        var n = 1
        while (target.exists()) target = File(folder, "${name.substringBeforeLast('.')} (${n++}).${name.substringAfterLast('.')}")
        file.copyTo(target)
        file.delete()
        MediaScannerConnection.scanFile(ctx, arrayOf(target.absolutePath), arrayOf(mime), null)
        return FileProvider.getUriForFile(ctx, "${ctx.packageName}.files", target)
    }

    private fun uniqueName(tree: DocumentFile, name: String): String {
        if (tree.findFile(name) == null) return name
        val base = name.substringBeforeLast('.')
        val ext = name.substringAfterLast('.', "")
        var n = 1
        while (tree.findFile("$base ($n).$ext") != null) n++
        return "$base ($n).$ext"
    }

    /** False when the saved file is gone (the user deleted or moved it, or the folder lost its permission). */
    fun exists(ctx: Context, uri: Uri): Boolean = try {
        ctx.contentResolver.openFileDescriptor(uri, "r")?.use { true } ?: false
    } catch (_: SecurityException) {
        false
    } catch (_: java.io.IOException) {
        false
    } catch (_: IllegalArgumentException) {
        false
    }

    /**
     * Delete the file behind a saved uri. True when it is gone afterwards (deleted now, or
     * already gone); false when the system refused and the file is still there.
     *
     * A file saved into a folder the user picked is a SAF document: ContentResolver.delete()
     * throws UnsupportedOperationException for those, so they go through DocumentsContract.
     */
    fun delete(ctx: Context, uri: Uri): Boolean {
        val done = try {
            if (DocumentsContract.isDocumentUri(ctx, uri)) DocumentsContract.deleteDocument(ctx.contentResolver, uri)
            else ctx.contentResolver.delete(uri, null, null) > 0
        } catch (e: Exception) {
            android.util.Log.w("VidGrab", "couldn't delete $uri", e)
            false
        }
        return done || !exists(ctx, uri)
    }

    fun open(ctx: Context, uri: Uri, name: String) {
        val i = Intent(Intent.ACTION_VIEW).setDataAndType(uri, mime(name))
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
        ctx.startActivity(Intent.createChooser(i, tr("Open with")).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
    }

    fun share(ctx: Context, uri: Uri, name: String) {
        val i = Intent(Intent.ACTION_SEND).setType(mime(name)).putExtra(Intent.EXTRA_STREAM, uri)
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        ctx.startActivity(Intent.createChooser(i, tr("Share")).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
    }

    /** "Show in folder": the picked folder in the Files app, else the system Downloads view. */
    fun openFolder(ctx: Context, settings: Settings) {
        val intents = buildList {
            if (settings.downloadTree.isNotEmpty()) {
                val tree = Uri.parse(settings.downloadTree)
                val doc = DocumentsContract.buildDocumentUriUsingTree(tree, DocumentsContract.getTreeDocumentId(tree))
                add(Intent(Intent.ACTION_VIEW).setDataAndType(doc, DocumentsContract.Document.MIME_TYPE_DIR)
                    .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION))
            } else if (Build.VERSION.SDK_INT >= 26) {
                val doc = Uri.parse("content://com.android.externalstorage.documents/document/primary%3ADownload%2FVidGrab")
                add(Intent(Intent.ACTION_VIEW).setDataAndType(doc, DocumentsContract.Document.MIME_TYPE_DIR))
            }
            add(Intent(android.app.DownloadManager.ACTION_VIEW_DOWNLOADS))
        }
        for (i in intents) {
            try {
                ctx.startActivity(i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)); return
            } catch (_: Exception) { }
        }
    }
}
