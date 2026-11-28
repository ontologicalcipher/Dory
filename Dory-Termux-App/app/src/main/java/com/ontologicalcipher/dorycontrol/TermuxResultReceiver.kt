package com.ontologicalcipher.dorycontrol

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

class TermuxResultReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val id = intent.getIntExtra("execution_id", -1)
        val result = intent.getBundleExtra("result")
        val stdout = result?.getString("stdout").orEmpty()
        val stderr = result?.getString("stderr").orEmpty()
        val exit = result?.getInt("exitCode", -1) ?: -1
        val error = result?.getString("errmsg").orEmpty()
        val text = buildString {
            if (stdout.isNotBlank()) append(stdout)
            if (stderr.isNotBlank()) append("\n[stderr]\n").append(stderr)
            if (error.isNotBlank()) append("\n[Termux error]\n").append(error)
            append("\n[exit code: ").append(exit).append("]")
        }
        MainActivity.deliver(id, text)
    }
}
