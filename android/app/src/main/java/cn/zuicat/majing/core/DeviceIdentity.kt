package cn.zuicat.majing.core

import cn.zuicat.majing.majingApp
import com.jcraft.jsch.JSch
import com.jcraft.jsch.KeyPair
import org.bouncycastle.crypto.generators.Ed25519KeyPairGenerator
import org.bouncycastle.crypto.params.Ed25519KeyGenerationParameters
import org.bouncycastle.crypto.params.Ed25519PrivateKeyParameters
import org.bouncycastle.crypto.params.Ed25519PublicKeyParameters
import org.bouncycastle.crypto.util.OpenSSHPrivateKeyUtil
import org.bouncycastle.crypto.util.OpenSSHPublicKeyUtil
import java.io.ByteArrayOutputStream
import java.io.File
import java.math.BigInteger
import java.nio.ByteBuffer
import java.security.MessageDigest
import java.security.SecureRandom
import java.util.Base64

/**
 * Manages the device's persistent Ed25519 identity (9-digit User ID matching PC sharetunnel.py)
 * and the universal SSH Ed25519 keypair (claude_toolbox_ed25519).
 */
object DeviceIdentity {

    @Volatile
    private var jschConfigured = false

    fun configureJschCrypto() {
        if (jschConfigured) return
        synchronized(this) {
            if (jschConfigured) return
            runCatching {
                JSch.setConfig("keypairgen.eddsa", "com.jcraft.jsch.bc.KeyPairGenEdDSA")
                JSch.setConfig("signature.ed25519", "com.jcraft.jsch.bc.SignatureEd25519")
                JSch.setConfig("signature.ed448", "com.jcraft.jsch.bc.SignatureEd448")
                JSch.setConfig("xdh", "com.jcraft.jsch.bc.XDH")
            }
            jschConfigured = true
        }
    }

    private fun majingDir(): File = File(majingApp.filesDir, "majing").apply { mkdirs() }
    private fun sshDir(): File = File(majingApp.filesDir, "ssh").apply { mkdirs() }

    private fun hostKeyFile(): File = File(majingDir(), "share_host_ed25519")
    fun universalPrivateKeyFile(): File = File(sshDir(), "claude_toolbox_ed25519")
    fun universalPublicKeyFile(): File = File(sshDir(), "claude_toolbox_ed25519.pub")

    /**
     * Exact formula matching Python sharetunnel.py:
     *   n = int.from_bytes(hashlib.sha256(pkey.asbytes()).digest()[:8], "big")
     *   return str(100_000_000 + (n % 900_000_000))
     * where pkey.asbytes() is the OpenSSH wire-format public key blob.
     */
    fun deriveDeviceIdFromPublicBlob(publicKeyBlob: ByteArray): String {
        val digest = MessageDigest.getInstance("SHA-256").digest(publicKeyBlob)
        val first8 = digest.copyOfRange(0, 8)
        val unsigned = BigInteger(1, first8)
        val mod = unsigned.mod(BigInteger.valueOf(900_000_000L)).toLong()
        return (100_000_000L + mod).toString()
    }

    /**
     * Extracts raw OpenSSH wire blob from an OpenSSH `.pub` line (`ssh-ed25519 AAAA... comment`).
     */
    fun publicBlobFromAuthorizedLine(pubLine: String): ByteArray {
        val parts = pubLine.trim().split(Regex("\\s+"))
        require(parts.size >= 2) { "Invalid OpenSSH public key line" }
        return Base64.getDecoder().decode(parts[1])
    }

    /**
     * Generates a genuine OpenSSH-format Ed25519 keypair (PEM private key + authorized_keys public line)
     * using BouncyCastle, 100% compatible with PC ssh-keygen, Paramiko, and mwiede:jsch.
     */
    fun generateEd25519KeyPair(comment: String): Pair<String, String> {
        val gen = Ed25519KeyPairGenerator()
        gen.init(Ed25519KeyGenerationParameters(SecureRandom()))
        val kp = gen.generateKeyPair()
        val priv = kp.private as Ed25519PrivateKeyParameters
        val pub = kp.public as Ed25519PublicKeyParameters

        val privBytes = OpenSSHPrivateKeyUtil.encodePrivateKey(priv)
        val b64Priv = Base64.getMimeEncoder(70, "\n".toByteArray(Charsets.US_ASCII)).encodeToString(privBytes)
        val privPem = "-----BEGIN OPENSSH PRIVATE KEY-----\n$b64Priv\n-----END OPENSSH PRIVATE KEY-----\n"

        val pubBlob = OpenSSHPublicKeyUtil.encodePublicKey(pub)
        val pubLine = "ssh-ed25519 ${Base64.getEncoder().encodeToString(pubBlob)} $comment"
        return privPem to pubLine
    }

    @Synchronized
    fun ensureDeviceHostKey(): Pair<ByteArray, String> {
        configureJschCrypto()
        val f = hostKeyFile()
        val jsch = JSch()
        if (!f.isFile) {
            val (privPem, pubLine) = generateEd25519KeyPair("majing-android-host")
            KeystoreCrypto.writeProtected(f, privPem.toByteArray(Charsets.UTF_8))
            File(majingDir(), "share_host_ed25519.pub").writeText(pubLine)
        }
        val pubFile = File(majingDir(), "share_host_ed25519.pub")
        val privBytes = KeystoreCrypto.readProtected(f) ?: run {
            f.delete()
            return ensureDeviceHostKey()
        }
        val pubText = if (pubFile.isFile) pubFile.readText().trim() else {
            val kp = KeyPair.load(jsch, privBytes, null)
            val pubOut = ByteArrayOutputStream()
            kp.writePublicKey(pubOut, "majing-android-host")
            kp.dispose()
            pubOut.toString(Charsets.UTF_8.name()).trim().also { pubFile.writeText(it) }
        }
        return privBytes to pubText
    }

    fun getDeviceId(): String {
        val (_, pubText) = ensureDeviceHostKey()
        return deriveDeviceIdFromPublicBlob(publicBlobFromAuthorizedLine(pubText))
    }

    @Synchronized
    fun ensureUniversalSshKey(): Pair<String, String> {
        configureJschCrypto()
        val privFile = universalPrivateKeyFile()
        val pubFile = universalPublicKeyFile()
        if (!privFile.isFile || !pubFile.isFile) {
            val (privPem, pubLine) = generateEd25519KeyPair("majing-toolbox")
            KeystoreCrypto.writeProtected(privFile, privPem.toByteArray(Charsets.UTF_8))
            pubFile.writeText(pubLine)
        }
        val privPem = KeystoreCrypto.readProtected(privFile)?.toString(Charsets.UTF_8) ?: run {
            privFile.delete()
            return ensureUniversalSshKey()
        }
        val pubLine = pubFile.readText().trim()
        return privPem to pubLine
    }

    @Synchronized
    fun importUniversalSshKey(privatePem: String, publicLine: String) {
        configureJschCrypto()
        if (privatePem.isBlank()) return
        val privBytes = privatePem.toByteArray(Charsets.UTF_8)
        val resolvedPub = if (publicLine.isNotBlank()) {
            publicLine.trim()
        } else {
            val jsch = JSch()
            val kp = KeyPair.load(jsch, privBytes, null)
            val out = ByteArrayOutputStream()
            kp.writePublicKey(out, "majing-toolbox")
            kp.dispose()
            out.toString(Charsets.UTF_8.name()).trim()
        }
        KeystoreCrypto.writeProtected(universalPrivateKeyFile(), privBytes)
        universalPublicKeyFile().writeText(resolvedPub)
    }

    fun universalPublicKeyFingerprint(): String {
        val (_, pub) = ensureUniversalSshKey()
        val blob = publicBlobFromAuthorizedLine(pub)
        val sha = MessageDigest.getInstance("SHA-256").digest(blob)
        val b64 = Base64.getEncoder().withoutPadding().encodeToString(sha)
        return "SHA256:$b64"
    }

    /** Utility for building raw OpenSSH wire blob for unit testing. */
    fun buildEd25519WireBlob(raw32PubKey: ByteArray): ByteArray {
        require(raw32PubKey.size == 32)
        val type = "ssh-ed25519".toByteArray(Charsets.US_ASCII)
        val buf = ByteBuffer.allocate(4 + type.size + 4 + raw32PubKey.size)
        buf.putInt(type.size).put(type).putInt(raw32PubKey.size).put(raw32PubKey)
        return buf.array()
    }
}
