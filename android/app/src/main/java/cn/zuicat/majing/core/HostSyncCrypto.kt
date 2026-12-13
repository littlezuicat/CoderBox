package cn.zuicat.majing.core

import org.bouncycastle.crypto.generators.Argon2BytesGenerator
import org.bouncycastle.crypto.params.Argon2Parameters
import org.json.JSONObject
import java.security.SecureRandom
import java.util.Base64
import javax.crypto.Cipher
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.SecretKeySpec

/**
 * 100% byte-compatible Argon2id + AES-256-GCM cryptography matching PC `vsync.py` / `hostsync.py`.
 *
 * Server endpoint (Option B - zero server changes):
 *   https://www.zuicat.cn/toolbox/api/vault
 *   - WRAP_AAD = "majing-sync-wrap-v1"
 *   - BLOB_AAD = "majing-sync-blob-v1"
 *   - KDF: Argon2id(t=3, m=64 MiB = 65536 KiB, p=4, len=32)
 */
object HostSyncCrypto {
    const val SYNC_URL = "https://www.zuicat.cn/toolbox/api/vault"
    const val SYNC_AUTO_URL = "https://www.zuicat.cn/toolbox/api/vault?ns=hosts"
    const val SCHEMA_HOSTS_V1 = "majing-hosts-v1"

    fun decodeSyncKey(base64Key: String): ByteArray = Base64.getDecoder().decode(base64Key)

    private val WRAP_AAD = "majing-sync-wrap-v1".toByteArray(Charsets.UTF_8)
    private val BLOB_AAD = "majing-sync-blob-v1".toByteArray(Charsets.UTF_8)
    private val rng = SecureRandom()

    fun randomKey32(): ByteArray = ByteArray(32).also { rng.nextBytes(it) }

    fun deriveArgon2id(
        password: String,
        salt: ByteArray,
        iterations: Int = 3,
        memoryMiB: Int = 64,
        lanes: Int = 4,
    ): ByteArray {
        val params = Argon2Parameters.Builder(Argon2Parameters.ARGON2_id)
            .withVersion(Argon2Parameters.ARGON2_VERSION_13)
            .withSalt(salt)
            .withIterations(iterations)
            .withMemoryAsKB(memoryMiB * 1024)
            .withParallelism(lanes)
            .build()
        val gen = Argon2BytesGenerator()
        gen.init(params)
        val out = ByteArray(32)
        gen.generateBytes(password.toByteArray(Charsets.UTF_8), out, 0, out.size)
        return out
    }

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

    fun makeWrap(password: String, syncKey: ByteArray): JSONObject {
        val salt = ByteArray(16).also { rng.nextBytes(it) }
        val nonce = ByteArray(12).also { rng.nextBytes(it) }
        val kek = deriveArgon2id(password, salt, iterations = 3, memoryMiB = 64, lanes = 4)
        val ct = aesGcmEncrypt(kek, nonce, syncKey, WRAP_AAD)
        val enc = Base64.getEncoder()
        return JSONObject()
            .put("kdf", "argon2id")
            .put("t", 3)
            .put("m", 64)
            .put("p", 4)
            .put("salt", enc.encodeToString(salt))
            .put("nonce", enc.encodeToString(nonce))
            .put("ct", enc.encodeToString(ct))
    }

    fun openWrap(password: String, wrap: JSONObject): ByteArray {
        val dec = Base64.getDecoder()
        val salt = dec.decode(wrap.getString("salt"))
        val nonce = dec.decode(wrap.getString("nonce"))
        val ct = dec.decode(wrap.getString("ct"))
        val t = wrap.optInt("t", 3)
        val m = wrap.optInt("m", 64)
        val p = wrap.optInt("p", 4)
        val kek = deriveArgon2id(password, salt, iterations = t, memoryMiB = m, lanes = p)
        return try {
            aesGcmDecrypt(kek, nonce, ct, WRAP_AAD)
        } catch (_: Exception) {
            throw IllegalArgumentException("同步口令不正确")
        }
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
            throw IllegalStateException("云端同步密文解不开（可能在其他设备重置过同步），请关闭后重新开启")
        }
    }
}
