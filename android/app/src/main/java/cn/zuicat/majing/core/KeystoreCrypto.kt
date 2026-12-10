package cn.zuicat.majing.core

import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import java.io.File
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * Android Keystore backed local encryption (Android equivalent of Windows DPAPI in account.py).
 */
object KeystoreCrypto {
    private const val ANDROID_KEYSTORE = "AndroidKeyStore"
    private const val KEY_ALIAS = "majing_local_master_aes_v1"
    private const val MAGIC_V1 = "A1"

    private fun getOrCreateKey(): SecretKey {
        val ks = KeyStore.getInstance(ANDROID_KEYSTORE).apply { load(null) }
        val existing = ks.getKey(KEY_ALIAS, null) as? SecretKey
        if (existing != null) return existing
        val gen = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, ANDROID_KEYSTORE)
        gen.init(
            KeyGenParameterSpec.Builder(
                KEY_ALIAS,
                KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT
            )
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256)
                .build()
        )
        return gen.generateKey()
    }

    fun protect(plain: ByteArray): ByteArray {
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, getOrCreateKey())
        val iv = cipher.iv // 12 bytes
        val ct = cipher.doFinal(plain)
        return ByteArray(2 + 1 + iv.size + ct.size).apply {
            this[0] = MAGIC_V1[0].code.toByte()
            this[1] = MAGIC_V1[1].code.toByte()
            this[2] = iv.size.toByte()
            System.arraycopy(iv, 0, this, 3, iv.size)
            System.arraycopy(ct, 0, this, 3 + iv.size, ct.size)
        }
    }

    fun unprotect(blob: ByteArray): ByteArray {
        require(blob.size > 4 && blob[0] == MAGIC_V1[0].code.toByte() && blob[1] == MAGIC_V1[1].code.toByte()) {
            "Invalid encrypted blob header"
        }
        val ivLen = blob[2].toInt() and 0xFF
        require(ivLen in 8..32 && blob.size > 3 + ivLen) { "Invalid IV length" }
        val iv = blob.copyOfRange(3, 3 + ivLen)
        val ct = blob.copyOfRange(3 + ivLen, blob.size)
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.DECRYPT_MODE, getOrCreateKey(), GCMParameterSpec(128, iv))
        return cipher.doFinal(ct)
    }

    fun writeProtected(file: File, plain: ByteArray) {
        file.parentFile?.mkdirs()
        val tmp = File(file.parentFile, "${file.name}.tmp")
        tmp.writeBytes(protect(plain))
        if (!tmp.renameTo(file)) {
            file.writeBytes(tmp.readBytes())
            tmp.delete()
        }
    }

    fun readProtected(file: File): ByteArray? {
        if (!file.isFile) return null
        return runCatching { unprotect(file.readBytes()) }.getOrNull()
    }
}
