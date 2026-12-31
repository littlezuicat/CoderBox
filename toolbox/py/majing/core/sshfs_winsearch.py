# -*- coding: utf-8 -*-
"""Windows 主机上按文件名、按内容搜索。

对方没有 find / grep，PowerShell 自己逐行比又太慢（几万行就要好几秒），所以带一小段 C# 过去，用系统自带的 .NET 现场编译（约 0.5 秒），不装东西。
整条命令要短于 cmd 的 8191 字，代码压缩后再带。规矩和 localhost.search_* 一致：跳过 .git 之类、不跟链接、超过 2MB 和二进制的不搜、每个文件最多 200 处。
"""
import base64
import gzip

from . import sshfs_base
from majing.core.sshconn import _run_long

_CS = r"""
using System;using System.IO;using System.Linq;using System.Text;using System.Text.RegularExpressions;using System.Collections.Generic;
public class MJ{
static DateTime end;static volatile bool late;static Regex rx;static string root;
static IEnumerable<string> Walk(HashSet<string> skip){
 var st=new Stack<string>();st.Push(root);
 while(st.Count>0){
  if(DateTime.UtcNow>end){late=true;yield break;}
  var x=st.Pop();FileSystemInfo[] a;
  try{a=new DirectoryInfo(x).GetFileSystemInfos();}catch(Exception){continue;}
  for(int i=a.Length-1;i>=0;i--)if(a[i] is DirectoryInfo&&(a[i].Attributes&FileAttributes.ReparsePoint)==0&&!skip.Contains(a[i].Name))st.Push(a[i].FullName);
  foreach(var f in a){var g=f as FileInfo;if(g!=null)yield return g.FullName;}
 }}
static string Rel(string p){return p.Substring(root.Length).TrimStart('\\').Replace('\\','/');}
static Regex Glob(string s){return s==""?null:new Regex("^(?:"+string.Join("|",s.Split('|').Select(g=>Regex.Escape(g).Replace("\\*",".*").Replace("\\?",".")).ToArray())+")$",RegexOptions.IgnoreCase);}
static List<string> Scan(string p){
 var r=new List<string>();
 try{
  if(DateTime.UtcNow>end){late=true;return r;}
  byte[] b;using(var f=new FileStream(p,FileMode.Open,FileAccess.Read,FileShare.ReadWrite|FileShare.Delete)){if(f.Length>2<<20)return r;b=new byte[f.Length];int n=0,k;while(n<b.Length&&(k=f.Read(b,n,b.Length-n))>0)n+=k;}
  if(Array.IndexOf(b,(byte)0,0,Math.Min(b.Length,8192))>=0)return r;
  string t;try{t=new UTF8Encoding(false,true).GetString(b);}catch(ArgumentException){t=Encoding.GetEncoding(54936).GetString(b);}
  t=t.TrimStart('\uFEFF');int i=0;
  foreach(var l in t.Split('\n')){i++;var s=l.TrimEnd('\r');if(rx.IsMatch(s)){r.Add(Rel(p)+"\t"+i+"\t"+(s.Length>2000?s.Substring(0,2000):s));if(r.Count>=200)break;}}
 }catch(Exception){}
 return r;}
public static void Run(string dir,string pat,bool cs,string inc,string exc,string skip,int limit,int secs){
 root=Path.GetFullPath(dir);if(!Directory.Exists(root))throw new Exception("打不开这个文件夹。");
 end=DateTime.UtcNow.AddSeconds(secs);int n=0;
 var w=new StreamWriter(Console.OpenStandardOutput(),new UTF8Encoding(false),65536);
 var all=Walk(new HashSet<string>(skip.Split('|'),StringComparer.OrdinalIgnoreCase));
 if(pat=="")foreach(var p in all){w.Write(Rel(p)+"\n");if(++n>limit)break;}
 else{
  try{rx=new Regex(pat,cs?RegexOptions.None:RegexOptions.IgnoreCase);}catch(ArgumentException e){throw new Exception("正则表达式不对："+e.Message);}
  Regex a=Glob(inc),b=Glob(exc);
  foreach(var r in all.Where(p=>{var m=Path.GetFileName(p);return(a==null||a.IsMatch(m))&&(b==null||!b.IsMatch(m));}).AsParallel().AsOrdered().WithMergeOptions(ParallelMergeOptions.NotBuffered).WithDegreeOfParallelism(4).Select(p=>Scan(p))){
   foreach(var l in r){w.Write(l+"\n");n++;}
   if(n>limit)break;}
 }
 w.Write(late?"\nLATE\n":"\nDONE\n");w.Flush();}
}"""
_PACK = base64.b64encode(gzip.compress(_CS.strip().encode("utf-8"), 9, mtime=0)).decode()
_PS = ("$ErrorActionPreference='Stop';trap{$e=$_.Exception;while($e.InnerException){$e=$e.InnerException};[Console]::OutputEncoding=[Text.Encoding]::UTF8;[Console]::Error.WriteLine($e.Message);exit 1};"
       "Add-Type -ReferencedAssemblies System.Core -TypeDefinition (New-Object IO.StreamReader((New-Object IO.Compression.GZipStream((New-Object IO.MemoryStream(,[Convert]::FromBase64String('%s'))),"
       "[IO.Compression.CompressionMode]::Decompress)),[Text.Encoding]::UTF8)).ReadToEnd();[MJ]::Run(%s)")


def win_search(c, root, pattern, case, includes, excludes, skip, limit, secs, stop=None):
    """返回 (一行行的结果, 是不是时间到了没翻完)。pattern 是 .NET 正则，空的表示只列文件名。"""
    q = lambda s: "'" + s.replace("'", "''") + "'"               # noqa: E731
    args = [q(sshfs_base._win_path(root)), q(pattern), "$true" if case else "$false", q("|".join(includes or [])), q("|".join(excludes or [])), q("|".join(skip)), str(int(limit)), str(int(secs))]
    cmd = sshfs_base._win_ps(_PS % (_PACK, ",".join(args)))
    if len(cmd) > 8100:
        raise ValueError("要搜的内容太长。")
    code, out, err = _run_long(c, cmd, secs + 15, cap=24 * 1024 * 1024, partial=True, stop=stop)
    if code not in (0, -1):
        raise ValueError((err.strip().splitlines() or ["搜索失败"])[0][:200])
    done, late = out.rstrip().endswith("\nDONE") or out.strip() == "DONE", out.rstrip().endswith("LATE")
    rows = out.replace("\r\n", "\n").split("\n")
    rows = rows[:-3] if done or late else rows[:-1]              # 没收完的：最后一行可能只有一半
    return [r for r in rows if r], not done
