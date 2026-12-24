package app.vidgrab

import android.annotation.SuppressLint
import android.app.Activity
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.webkit.CookieManager
import android.webkit.WebView
import android.webkit.WebViewClient
import java.io.File

/**
 * Sign in to X once, with the user's own account, inside VidGrab. X shows some posts only to
 * signed-in people; the engine then reads the session from VidGrab/x-cookies.txt (the same file
 * and format the desktop's vidgrab/xlogin.py writes). The password goes to X only: we keep
 * nothing but X's own cookies, and only once X has set its session cookie.
 */
class XLoginActivity : Activity() {
    private lateinit var web: WebView
    private val handler = Handler(Looper.getMainLooper())
    private val startedAt = System.currentTimeMillis()

    private var lastSession: String? = null
    private var sameFor = 0

    /** X replaces its ct0 cookie just after it sets the session, and refuses the pair when the
     *  two don't match: take the cookies only once both stayed the same for a few looks. */
    private fun settled(header: String?): Boolean {
        val now = XLogin.session(header) ?: return false
        sameFor = if (now == lastSession) sameFor + 1 else 0
        lastSession = now
        return sameFor >= 3
    }

    private val poll = object : Runnable {
        override fun run() {
            val header = CookieManager.getInstance().getCookie("https://x.com")
            if (settled(header) && XLogin.saveFrom(this@XLoginActivity, header)) {
                setResult(RESULT_OK)
                finish()
                return
            }
            if (System.currentTimeMillis() - startedAt < 20 * 60_000L) handler.postDelayed(this, 1500)
        }
    }

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        title = tr("Sign in to X")
        CookieManager.getInstance().setAcceptCookie(true)
        web = WebView(this).apply {
            settings.javaScriptEnabled = true
            settings.domStorageEnabled = true
            // X turns away pages that say they are an in-app WebView ("; wv")
            settings.userAgentString = settings.userAgentString.replace("; wv)", ")")
            CookieManager.getInstance().setAcceptThirdPartyCookies(this, true)
            webViewClient = WebViewClient()
            loadUrl(XLogin.LOGIN_URL)
        }
        setContentView(web)
        handler.postDelayed(poll, 1500)
    }

    @Deprecated("Deprecated in Java")
    override fun onBackPressed() {
        if (web.canGoBack()) web.goBack() else super.onBackPressed()
    }

    override fun onDestroy() {
        handler.removeCallbacks(poll)
        web.destroy()
        super.onDestroy()
    }
}

object XLogin {
    const val LOGIN_URL = "https://x.com/i/flow/login"
    private const val SESSION = "auth_token"
    private val DOMAINS = listOf(".x.com", ".twitter.com")

    fun file(ctx: android.content.Context) = File(File(ctx.filesDir, "VidGrab"), "x-cookies.txt")

    fun signedIn(ctx: android.content.Context) = file(ctx).exists()

    /** The two cookies that must belong together (auth_token and ct0), or null until both are there. */
    fun session(header: String?): String? {
        val parts = header.orEmpty().split(";").map { it.trim() }
        val token = parts.firstOrNull { it.startsWith("$SESSION=") && it.length > SESSION.length + 1 } ?: return null
        val csrf = parts.firstOrNull { it.startsWith("ct0=") && it.length > 4 } ?: return null
        return "$token;$csrf"
    }

    /** Writes X's cookies ("a=1; b=2" from CookieManager) once the session cookie is there. */
    fun saveFrom(ctx: android.content.Context, header: String?): Boolean {
        if (header.isNullOrBlank()) return false
        val pairs = header.split(";").mapNotNull {
            val kv = it.trim().split("=", limit = 2)
            if (kv.size == 2 && kv[0].isNotEmpty()) kv[0] to kv[1] else null
        }
        if (pairs.none { it.first == SESSION && it.second.isNotEmpty() }) return false
        val expiry = System.currentTimeMillis() / 1000 + 365L * 24 * 3600
        val lines = StringBuilder("# Netscape HTTP Cookie File\n# VidGrab: your X sign-in. Delete it (Settings > Sign out) to sign out.\n")
        for (d in DOMAINS) for ((k, v) in pairs) {
            // the session cookies are HttpOnly on X; marking them so matches the desktop file
            val prefix = if (k == SESSION) "#HttpOnly_" else ""
            lines.append("$prefix$d\tTRUE\t/\tTRUE\t$expiry\t$k\t$v\n")
        }
        val f = file(ctx)
        f.parentFile?.mkdirs()
        val tmp = File(f.parentFile, f.name + ".tmp")
        tmp.writeText(lines.toString())
        tmp.setReadable(false, false); tmp.setReadable(true, true)
        return tmp.renameTo(f)
    }

    fun signOut(ctx: android.content.Context) {
        file(ctx).delete()
        CookieManager.getInstance().apply { removeAllCookies(null); flush() }
    }
}
