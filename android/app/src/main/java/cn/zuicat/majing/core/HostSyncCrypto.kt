package cn.zuicat.majing.core

import org.json.JSONObject
import java.security.SecureRandom
import java.util.Base64
import javax.crypto.Cipher
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.SecretKeySpec

/** 主机同步的加解密（AES-256-GCM），格式和电脑版 hostsync.py 一样。 */
object HostSyncCrypto {
    const val SYNC_AUTO_URL = "https://www.zuicat.cn/toolbox/api/vault?ns=hosts"
    const val SCHEMA_HOSTS_V1 = "majing-hosts-v1"

    fun decodeSyncKey(base64Key: String): ByteArray = Base64.getDecoder().decode(base64Key)

    private val BLOB_AAD = "majing-sync-blob-v1".toByteArray(Charsets.UTF_8)
    private val rng = SecureRandom()

    private fun aesGcmEncrypt(key: ByteArray, nonce: ByteArray, plain: ByteArray, aad: ByteArray): ByteArray {
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, SecretKeySpec(key, "AES"), GCMParameterSpec(128, nonce))
        cipher.updateAAD(aad)
        return cipher.doFinal(plain)
    }

    private fun aesGcmDecrypt(key: ByteArray, nonce: ByteArray, ct: ByteArray, aad: ByteArray): ByteArray {
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.DECRYPT_MODE, SecretKeySpec(key, "AES"), GCMParameterSpec(128, nonce))
        cipher.updateAAD(aad)
        return cipher.doFinal(ct)
    }

    fun sealBlob(syncKey: ByteArray, payloadJson: String): JSONObject {
        val nonce = ByteArray(12).also { rng.nextBytes(it) }
        val ct = aesGcmEncrypt(syncKey, nonce, payloadJson.toByteArray(Charsets.UTF_8), BLOB_AAD)
        val enc = Base64.getEncoder()
        return JSONObject()
            .put("v", 1)
            .put("nonce", enc.encodeToString(nonce))
            .put("ct", enc.encodeToString(ct))
    }

    fun unsealBlob(syncKey: ByteArray, blob: JSONObject): String {
        val dec = Base64.getDecoder()
        val nonce = dec.decode(blob.getString("nonce"))
        val ct = dec.decode(blob.getString("ct"))
        return try {
            aesGcmDecrypt(syncKey, nonce, ct, BLOB_AAD).toString(Charsets.UTF_8)
        } catch (_: Exception) {
            throw IllegalStateException("云端的主机列表解不开")
        }
    }
}
