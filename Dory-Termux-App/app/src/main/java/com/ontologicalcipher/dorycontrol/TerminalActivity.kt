package com.ontologicalcipher.dorycontrol

import android.app.Activity
import android.os.Bundle
import android.graphics.Color
import android.view.ViewGroup
import android.widget.*
import java.io.BufferedReader
import java.io.InputStreamReader
import java.io.OutputStreamWriter
import kotlin.concurrent.thread

class TerminalActivity : Activity() {

    private lateinit var output: TextView
    private lateinit var input: EditText
    private lateinit var scroll: ScrollView

    private var shell: Process? = null
    private var writer: OutputStreamWriter? = null

    private val marker = "__DORY_COMMAND_FINISHED__"

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        window.statusBarColor = Color.rgb(10, 12, 18)
        window.navigationBarColor = Color.rgb(10, 12, 18)

        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(16, 16, 16, 16)
            setBackgroundColor(Color.rgb(10, 12, 18))
        }

        val title = TextView(this).apply {
            text = "DORY TERMINAL"
            textSize = 20f
            setTextColor(Color.rgb(100, 200, 255))
            setPadding(0, 0, 0, 12)
        }

        scroll = ScrollView(this)

        output = TextView(this).apply {
            text = "Dory embedded shell\n"
            textSize = 14f
            typeface = android.graphics.Typeface.MONOSPACE
            setTextColor(Color.rgb(190, 230, 190))
            setPadding(10, 10, 10, 10)
            setTextIsSelectable(true)
        }

        scroll.addView(output)

        input = EditText(this).apply {
            hint = "Enter command..."
            setSingleLine(true)
            textSize = 15f
            typeface = android.graphics.Typeface.MONOSPACE
            setTextColor(Color.WHITE)
            setHintTextColor(Color.GRAY)
        }

        val runButton = Button(this).apply {
            text = "RUN"
            setOnClickListener { runCommand() }
        }

        val clearButton = Button(this).apply {
            text = "CLEAR"
            setOnClickListener { output.text = "" }
        }

        val inputRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            addView(input, LinearLayout.LayoutParams(0, -2, 1f))
            addView(runButton)
        }

        root.addView(title)
        root.addView(
            scroll,
            LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                0,
                1f
            )
        )
        root.addView(inputRow)
        root.addView(clearButton)

        setContentView(root)
        startShell()
    }

    private fun startShell() {
        try {
            shell = ProcessBuilder("/system/bin/sh")
                .redirectErrorStream(true)
                .start()

            writer = OutputStreamWriter(shell!!.outputStream)

            val reader = BufferedReader(
                InputStreamReader(shell!!.inputStream)
            )

            thread {
                try {
                    while (true) {
                        val line = reader.readLine() ?: break

                        if (line == marker) {
                            runOnUiThread {
                                appendOutput("\n")
                            }
                        } else {
                            runOnUiThread {
                                appendOutput(line + "\n")
                            }
                        }
                    }
                } catch (e: Exception) {
                    runOnUiThread {
                        appendOutput("\nShell stopped: ${e.message}\n")
                    }
                }
            }

            appendOutput("Shell started.\n")
            appendOutput("Type commands below.\n\n")

        } catch (e: Exception) {
            appendOutput("Could not start shell: ${e.message}\n")
        }
    }

    private fun runCommand() {
        val command = input.text.toString().trim()
        if (command.isEmpty()) return

        appendOutput("$ $command\n")
        input.text.clear()

        try {
            writer?.apply {
                write(command)
                write("\necho $marker\n")
                flush()
            } ?: appendOutput("Shell is not running.\n")
        } catch (e: Exception) {
            appendOutput("Command error: ${e.message}\n")
        }
    }

    private fun appendOutput(text: String) {
        output.append(text)
        scroll.post {
            scroll.fullScroll(ScrollView.FOCUS_DOWN)
        }
    }

    override fun onDestroy() {
        try {
            writer?.close()
            shell?.destroy()
        } catch (_: Exception) {
        }

        super.onDestroy()
    }
}
