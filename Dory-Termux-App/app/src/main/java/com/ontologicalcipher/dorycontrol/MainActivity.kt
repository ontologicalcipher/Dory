package com.ontologicalcipher.dorycontrol

import android.app.Activity
import android.app.PendingIntent
import android.content.Intent
import android.graphics.Color
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.text.InputType
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicInteger

class MainActivity : Activity() {
    private val worker = Executors.newSingleThreadExecutor()
    private lateinit var status: TextView
    private lateinit var output: TextView
    private lateinit var commandInput: EditText
    private lateinit var chatInput: EditText
    private lateinit var filePath: EditText
    private lateinit var fileEditor: EditText
    private var currentPage = "AI"

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        active = this
        buildUi()
        append("Dory AI • Termux-connected build")
        append("AI uses Dory's local model server. Terminal commands run in Termux.")
    }

    private fun buildUi() {
        val base = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.rgb(10, 13, 19))
            setPadding(dp(12), dp(10), dp(12), dp(8))
        }
        val header = TextView(this).apply {
            text = "DORY  /  AI CONTROL"
            textSize = 21f
            setTextColor(Color.rgb(113, 207, 255))
            setPadding(0, dp(4), 0, dp(4))
        }
        base.addView(header, matchWrap())
        status = TextView(this).apply {
            text = "Termux bridge • local AI"
            textSize = 12f
            setTextColor(Color.LTGRAY)
        }
        base.addView(status, matchWrap())

        val nav = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        nav.addView(button("DORY AI") { showPage("AI") }, weight())
        nav.addView(button("TERMINAL") { showPage("TERMINAL") }, weight())
        nav.addView(button("AI FILES") { showPage("FILES") }, weight())
        base.addView(nav, matchWrap())

        val pageHost = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(0, dp(8), 0, 0)
        }
        base.addView(pageHost, LinearLayout.LayoutParams(-1, 0, 1f))
        val scroll = ScrollView(this).apply {
            isFillViewport = true
            addView(base)
        }
        setContentView(scroll)
        host = pageHost
        showPage("AI")
    }

    private lateinit var host: LinearLayout

    private fun showPage(page: String) {
        currentPage = page
        host.removeAllViews()
        when (page) {
            "AI" -> buildAiPage()
            "TERMINAL" -> buildTerminalPage()
            else -> buildFilesPage()
        }
        status.text = when (page) {
            "AI" -> "Dory model • Termux local backend"
            "TERMINAL" -> "Embedded Android shell inside Dory"
            else -> "Edit Dory source and training files"
        }
    }

    private fun buildAiPage() {
        host.addView(section("DORY CHAT"))
        val chat = TextView(this).apply {
            text = "Dory: Start the local AI server, then send a message.\n"
            textSize = 14f
            setTextColor(Color.rgb(218, 228, 239))
            setPadding(dp(10), dp(10), dp(10), dp(10))
            setBackgroundColor(Color.rgb(17, 22, 31))
            setTextIsSelectable(true)
        }
        host.addView(chat, LinearLayout.LayoutParams(-1, dp(250)))
        chatInput = EditText(this).apply {
            hint = "Message Dory..."
            minLines = 2
            maxLines = 4
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_MULTI_LINE
            setTextColor(Color.WHITE); setHintTextColor(Color.GRAY)
        }
        host.addView(chatInput, matchWrap())
        val row = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        row.addView(button("SEND") {
            val prompt = chatInput.text.toString().trim()
            if (prompt.isNotEmpty()) {
                chat.append("\nYou: $prompt\nDory: thinking...\n")
                chatInput.setText("")
                worker.execute {
                    val reply = askDory(prompt)
                    runOnUiThread { chat.append("$reply\n\n") }
                }
            }
        }, weight())
        row.addView(button("START AI") {
            runTermux("cd ~/dory-ai/research/Dory && (nohup python dory_app_server.py > ~/.dory-app-server.log 2>&1 &)", true) {
                append("Dory server start requested. Check ~/.dory-app-server.log if unavailable.")
            }
        }, weight())
        row.addView(button("RELOAD") {
            worker.execute {
                val result = postJson("/reload", JSONObject())
                runOnUiThread { append("Model reload: $result") }
            }
        }, weight())
        host.addView(row, matchWrap())
        host.addView(button("TRAIN DORY (train.py)") {
            runTermux("cd ~/dory-ai/research/Dory && python train.py", false) {
                append("Training command finished. Press RELOAD to load the new checkpoint.")
            }
        }, matchWrap())
        host.addView(button("OPEN TERMUX INTERACTIVE") { openTermux() }, matchWrap())
        host.addView(button("CLEAR CHAT") { chat.text = "Dory: Chat display cleared.\n" }, matchWrap())
    }

    private fun buildTerminalPage() {
        host.addView(section("DORY EMBEDDED TERMINAL"))

        val hint = TextView(this).apply {
            text = "Terminal runs directly inside Dory. It does not launch the Termux app."
            textSize = 13f
            setTextColor(Color.LTGRAY)
            setPadding(dp(8), dp(8), dp(8), dp(16))
        }

        host.addView(hint, matchWrap())

        host.addView(button("OPEN DORY TERMINAL") {
            startActivity(
                android.content.Intent(
                    this@MainActivity,
                    TerminalActivity::class.java
                )
            )
        }, matchWrap())
    }

    private fun buildFilesPage() {
        host.addView(section("DORY SOURCE EDITOR"))
        val note = TextView(this).apply {
            text = "Edit Dory files in her Termux project. Save writes the file; use TRAIN or RELOAD to apply model changes."
            textSize = 12f
            setTextColor(Color.LTGRAY)
        }
        host.addView(note, matchWrap())
        filePath = EditText(this).apply {
            setText("dory_app_server.py")
            hint = "File path inside Dory project"
            setSingleLine(true)
            setTextColor(Color.WHITE); setHintTextColor(Color.GRAY)
        }
        host.addView(filePath, matchWrap())
        fileEditor = EditText(this).apply {
            hint = "File contents"
            gravity = Gravity.TOP
            minLines = 8
            maxLines = 20
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_MULTI_LINE
            setTextColor(Color.WHITE); setHintTextColor(Color.GRAY)
            setBackgroundColor(Color.rgb(17, 22, 31))
            setPadding(dp(8), dp(8), dp(8), dp(8))
        }
        host.addView(fileEditor, LinearLayout.LayoutParams(-1, 0, 1f))
        val row = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        row.addView(button("OPEN FILE") { loadFile() }, weight())
        row.addView(button("SAVE FILE") { saveFile() }, weight())
        host.addView(row, matchWrap())
        host.addView(button("OPEN DORY PROJECT IN TERMUX") {
            runTermux("cd ~/dory-ai/research/Dory && pwd && ls -la", false) { }
        }, matchWrap())
    }

    private fun loadFile() {
        val path = safeRelative(filePath.text.toString())
        val q = shellQuote("\$HOME/dory-ai/research/Dory/$path")
        runTermux("base64 -w 0 $q", true) { result ->
            try {
                val clean = result.substringAfterLast("\n", result).trim()
                val decoded = android.util.Base64.decode(clean, android.util.Base64.DEFAULT)
                fileEditor.setText(String(decoded, Charsets.UTF_8))
                append("Loaded $path")
            } catch (e: Exception) { append("File load failed: ${e.message}") }
        }
    }

    private fun saveFile() {
        val path = safeRelative(filePath.text.toString())
        val q = shellQuote("\$HOME/dory-ai/research/Dory/$path")
        val b64 = android.util.Base64.encodeToString(fileEditor.text.toString().toByteArray(Charsets.UTF_8), android.util.Base64.NO_WRAP)
        val cmd = "mkdir -p \$(dirname $q) && printf '%s' '$b64' | base64 -d > $q"
        runTermux(cmd, true) { append("Saved $path") }
    }

    private fun safeRelative(raw: String): String {
        val value = raw.trim().removePrefix("./")
        require(value.isNotBlank() && !value.startsWith("/") && value.split("/").none { it == ".." }) {
            "Use a relative path inside the Dory project (no .. or absolute paths)."
        }
        return value
    }

    private fun shellQuote(s: String): String = "'" + s.replace("'", "'\\''") + "'"

    private fun askDory(message: String): String {
        return try {
            val result = postJson("/chat", JSONObject().put("message", message))
            JSONObject(result).optString("reply", result)
        } catch (e: Exception) {
            "Dory AI server is not reachable. Tap START AI. Error: ${e.message}"
        }
    }

    private fun postJson(path: String, body: JSONObject): String {
        val conn = (URL("http://127.0.0.1:8765$path").openConnection() as HttpURLConnection)
        conn.requestMethod = "POST"
        conn.connectTimeout = 5000
        conn.readTimeout = 180000
        conn.doOutput = true
        conn.setRequestProperty("Content-Type", "application/json")
        conn.outputStream.use { it.write(body.toString().toByteArray(Charsets.UTF_8)) }
        val code = conn.responseCode
        val stream = if (code in 200..299) conn.inputStream else conn.errorStream
        val text = stream.bufferedReader().use { it.readText() }
        conn.disconnect()
        if (code !in 200..299) throw IllegalStateException("HTTP $code: $text")
        return text
    }

    private fun runTermux(command: String, background: Boolean, done: (String) -> Unit) {
        val id = nextId.getAndIncrement()
        callbacks[id] = { result ->
            runOnUiThread {
                append(result)
                done(result)
            }
        }
        try {
            val resultIntent = Intent(this, TermuxResultReceiver::class.java).apply {
                action = "com.ontologicalcipher.dorycontrol.TERMUX_RESULT"
                putExtra("execution_id", id)
            }
            val flags = PendingIntent.FLAG_ONE_SHOT or
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) PendingIntent.FLAG_MUTABLE else 0
            val pending = PendingIntent.getBroadcast(this, id, resultIntent, flags)

            val intent = Intent().apply {
                setClassName("com.termux", "com.termux.app.RunCommandService")
                action = "com.termux.RUN_COMMAND"
                putExtra("com.termux.RUN_COMMAND_PATH", "/data/data/com.termux/files/usr/bin/bash")
                putExtra("com.termux.RUN_COMMAND_ARGUMENTS", arrayOf("-lc", command))
                putExtra("com.termux.RUN_COMMAND_WORKDIR", "~/dory-ai/research/Dory")
                putExtra("com.termux.RUN_COMMAND_BACKGROUND", background)
                putExtra("com.termux.RUN_COMMAND_SESSION_ACTION", 3)
                putExtra("com.termux.RUN_COMMAND_COMMAND_LABEL", "Dory command")
                putExtra("com.termux.RUN_COMMAND_COMMAND_DESCRIPTION", "Command requested from Dory Control Center")
                putExtra("com.termux.RUN_COMMAND_PENDING_INTENT", pending)
            }
            startService(intent)
        } catch (e: Exception) {
            callbacks.remove(id)
            append("Termux bridge error: ${e.message}. Check RUN_COMMAND permission and allow-external-apps.")
        }
    }

    private fun openTermux() {
        try {
            val intent = Intent(Intent.ACTION_MAIN).apply {
                setClassName("com.termux", "com.termux.app.TermuxActivity")
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            }
            startActivity(intent)
        } catch (e: Exception) {
            append("Termux not found. Install Termux and grant Dory the RUN_COMMAND permission.")
        }
    }

    private fun append(text: String) {
        runOnUiThread {
            if (!::output.isInitialized) {
                status.text = text.take(150)
                return@runOnUiThread
            }
            output.append("\n$text\n")
        }
    }

    private fun section(text: String) = TextView(this).apply {
        this.text = text
        textSize = 15f
        setTextColor(Color.rgb(122, 196, 255))
        setPadding(0, dp(8), 0, dp(8))
    }

    private fun button(label: String, action: () -> Unit) = Button(this).apply {
        text = label
        textSize = 11f
        setOnClickListener { action() }
    }

    private fun matchWrap() = LinearLayout.LayoutParams(-1, ViewGroup.LayoutParams.WRAP_CONTENT)
    private fun weight() = LinearLayout.LayoutParams(0, dp(48), 1f)
    private fun dp(v: Int) = (v * resources.displayMetrics.density).toInt()

    override fun onDestroy() {
        if (active === this) active = null
        worker.shutdownNow()
        super.onDestroy()
    }

    companion object {
        @Volatile var active: MainActivity? = null
        val callbacks = ConcurrentHashMap<Int, (String) -> Unit>()
        val nextId = AtomicInteger(1000)
        fun deliver(id: Int, output: String) {
            callbacks.remove(id)?.invoke(output)
        }
    }
}
