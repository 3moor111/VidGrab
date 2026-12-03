package app.vidgrab.ui

import android.net.Uri
import androidx.annotation.OptIn
import androidx.media3.common.C
import androidx.media3.common.util.UnstableApi
import androidx.media3.datasource.DataSource
import androidx.media3.datasource.DataSpec
import androidx.media3.datasource.TransferListener

/**
 * Reads a progressive stream in bounded byte ranges ("bytes=0-8388607", then the next piece…),
 * the way yt-dlp downloads. Some CDNs (Bilibili's, for one) refuse the open-ended range a player
 * normally asks for, and others throttle it. A server that ignores ranges is read straight through.
 */
@OptIn(UnstableApi::class)
class ChunkedDataSource(private val upstream: DataSource, private val chunk: Long = 8L shl 20) : DataSource {
    class Factory(private val upstream: DataSource.Factory) : DataSource.Factory {
        override fun createDataSource(): DataSource = ChunkedDataSource(upstream.createDataSource())
    }

    private var spec: DataSpec? = null
    private var pos = 0L               // next byte to read, in the file
    private var end = C.LENGTH_UNSET.toLong()   // one past the last byte wanted, when known
    private var leftInPiece = 0L
    private var ranged = true          // false: the server sent the whole file, read it through
    private var opened = false

    override fun addTransferListener(transferListener: TransferListener) = upstream.addTransferListener(transferListener)

    override fun open(dataSpec: DataSpec): Long {
        spec = dataSpec
        pos = dataSpec.position
        end = if (dataSpec.length != C.LENGTH_UNSET.toLong()) pos + dataSpec.length else C.LENGTH_UNSET.toLong()
        openPiece()
        val total = totalSize()
        if (end == C.LENGTH_UNSET.toLong() && total != null) end = total
        return if (end != C.LENGTH_UNSET.toLong()) end - dataSpec.position else C.LENGTH_UNSET.toLong()
    }

    private fun openPiece() {
        val s = spec!!
        var len = chunk
        if (end != C.LENGTH_UNSET.toLong()) len = minOf(len, end - pos)
        val got = upstream.open(s.buildUpon().setPosition(pos).setLength(len).build())
        opened = true
        // No Content-Range: the server ignored the range and sends everything from here on.
        ranged = upstream.responseHeaders.keys.any { it.equals("Content-Range", true) }
        leftInPiece = if (ranged) (if (got != C.LENGTH_UNSET.toLong()) got else len) else Long.MAX_VALUE
    }

    /** The file's size from "Content-Range: bytes 0-8388607/123456789". */
    private fun totalSize(): Long? = upstream.responseHeaders.entries
        .firstOrNull { it.key.equals("Content-Range", true) }?.value?.firstOrNull()
        ?.substringAfterLast('/')?.toLongOrNull()

    override fun read(buffer: ByteArray, offset: Int, length: Int): Int {
        if (length == 0) return 0
        if (end != C.LENGTH_UNSET.toLong() && pos >= end) return C.RESULT_END_OF_INPUT
        if (ranged && leftInPiece == 0L) {
            upstream.close()
            opened = false
            openPiece()
        }
        val n = upstream.read(buffer, offset, if (ranged) minOf(length.toLong(), leftInPiece).toInt() else length)
        if (n == C.RESULT_END_OF_INPUT) return n
        pos += n
        if (ranged) leftInPiece -= n
        return n
    }

    override fun getUri(): Uri? = upstream.uri

    override fun getResponseHeaders(): Map<String, List<String>> = upstream.responseHeaders

    override fun close() {
        if (opened) upstream.close()
        opened = false
        spec = null
    }
}
