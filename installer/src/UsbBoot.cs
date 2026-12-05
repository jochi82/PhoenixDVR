using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;

namespace PhoenixSetup {
 // The Phoenix boot entry on the USB stick (phoenix/boot.txt and the bKR.txt file that the
 // DVR's STARTUP points at). After installation it starts Phoenix from the internal HDD; the
 // prepared stick's own entries start the temporary Alpine environment (installer/recovery).
 // Copies are kept on this PC and on the stick itself (phoenix/phoenix-boot/) so a stick can
 // be rebuilt, or switched between recovery and Phoenix, without the DVR.
 public static class UsbBoot {
  public const string PhoenixMarker="/hdd-selector";
  public const string StickBackup="phoenix-boot";
  static readonly Regex EntryName=new Regex(@"^(boot|b[01][01])\.txt$",RegexOptions.IgnoreCase);
  public static string PcFolder{get{return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"Phoenix","UsbBoot");}}
  public static bool IsPhoenix(string text){return text!=null&&text.Contains(PhoenixMarker)&&text.StartsWith("boot ")&&text.Length<4096;}
  public static bool IsEntryName(string name){return name!=null&&EntryName.IsMatch(name);}

  // From the installation receipt: {"boot_entry":"b01.txt","boot_script":"boot flash0..."}.
  public static string SaveFromReceipt(IDictionary<string,object> receipt,string folder=null){
   object entry,script;
   if(receipt==null||!receipt.TryGetValue("boot_entry",out entry)||!receipt.TryGetValue("boot_script",out script))return null;
   var files=new Dictionary<string,string>{{"boot.txt",Convert.ToString(script)},{Convert.ToString(entry),Convert.ToString(script)}};
   object host;string label=receipt.TryGetValue("hostname",out host)?Convert.ToString(host):"phoenix";
   return Save(files,label,folder);
  }

  // Writes the files to PcFolder\latest and a dated copy. Returns the latest folder.
  public static string Save(Dictionary<string,string> files,string label,string folder=null){
   folder=folder??PcFolder;
   foreach(var pair in files)if(!IsEntryName(pair.Key)||!IsPhoenix(pair.Value))throw new InvalidDataException("Not a Phoenix boot entry: "+pair.Key);
   if(files.Count==0)throw new InvalidDataException("No Phoenix boot entry to save");
   string safe=Regex.Replace(label??"phoenix","[^A-Za-z0-9-]","");if(safe.Length==0)safe="phoenix";
   string latest=Path.Combine(folder,"latest"),dated=Path.Combine(folder,DateTime.Now.ToString("yyyyMMdd-HHmmss")+"-"+safe);
   foreach(string target in new[]{dated,latest}){
    Directory.CreateDirectory(target);
    foreach(string old in Directory.GetFiles(target,"*.txt"))if(target==latest)File.Delete(old);
    foreach(var pair in files)Write(Path.Combine(target,pair.Key),pair.Value);
    File.WriteAllText(Path.Combine(target,"README.txt"),"Phoenix USB boot entry, saved by Phoenix Setup.\r\nUse Fix a problem > Create a new USB stick to put it on a fresh stick.\r\n");
   }
   return latest;
  }

  public static Dictionary<string,string> Load(string folder){
   var files=new Dictionary<string,string>(StringComparer.OrdinalIgnoreCase);
   if(folder==null||!Directory.Exists(folder))return files;
   foreach(string path in Directory.GetFiles(folder,"*.txt")){
    string name=Path.GetFileName(path).ToLowerInvariant();if(!IsEntryName(name))continue;
    string text=File.ReadAllText(path,Encoding.ASCII);if(IsPhoenix(text))files[name]=text;
   }
   return files;
  }
  public static Dictionary<string,string> LoadSaved(string folder=null){return Load(Path.Combine(folder??PcFolder,"latest"));}

  // The Phoenix entries currently on a stick: active ones, else its own backup copy.
  public static Dictionary<string,string> FromStick(string root){
   var active=Load(Path.Combine(root,"phoenix"));
   return active.Count>0?active:Load(Path.Combine(root,"phoenix",StickBackup));
  }

  static void Write(string path,string text){
   byte[] data=Encoding.ASCII.GetBytes(text);
   File.WriteAllBytes(path,data);
   using(var flush=new FileStream(path,FileMode.Open,FileAccess.ReadWrite,FileShare.Read))flush.Flush(true);
   if(!Same(File.ReadAllBytes(path),data))throw new IOException("USB readback failed: "+Path.GetFileName(path));
  }
  static bool Same(byte[] a,byte[] b){if(a.Length!=b.Length)return false;for(int i=0;i<a.Length;i++)if(a[i]!=b[i])return false;return true;}

  public static void RequireStick(string root){
   if(!File.Exists(Path.Combine(root,"phoenix","usb-id.txt"))||!File.Exists(Path.Combine(root,"payload.json")))
    throw new IOException("This doesn't look like a Phoenix USB stick (phoenix\\usb-id.txt is missing). Choose the stick from the DVR.");
  }

  // Recovery: the stick's own temporary-Alpine entries from the verified payload. The Phoenix
  // entries are kept on the stick (phoenix\phoenix-boot) and on this PC first.
  public static string SetRecovery(string root,string bundle,Action<string> progress){
   RequireStick(root);var manifest=Usb.Validate(bundle);
   var phoenix=FromStick(root);
   if(phoenix.Count==0)throw new IOException("No Phoenix boot entry was found on this stick or in its backup folder, so it could not be switched back later. Nothing was changed.");
   progress("Keeping a copy of the Phoenix boot entry");
   KeepOnStick(root,phoenix);Save(phoenix,"from-usb");
   foreach(var f in manifest.Files){
    string name=Path.GetFileName(f.Path);
    if(!f.Path.StartsWith("phoenix/",StringComparison.Ordinal)||!IsEntryName(name))continue;
    progress("Writing recovery entry "+name);
    string source=Usb.Resolve(bundle,f.Path);if(Json.Sha(source)!=f.Sha256)throw new InvalidDataException("Payload checksum mismatch: "+f.Path);
    Write(Usb.Resolve(root,f.Path),File.ReadAllText(source,Encoding.ASCII));
   }
   return "The stick now starts the recovery environment (temporary Alpine). Choose Change bootup > Boot Phoenix to switch back.";
  }

  // Phoenix: the entries kept on the stick, else the copy saved on this PC.
  public static string SetPhoenix(string root,Action<string> progress){
   RequireStick(root);
   var files=Load(Path.Combine(root,"phoenix",StickBackup));
   string source="the copy on the stick";
   if(files.Count==0){files=LoadSaved();source="the copy saved on this PC";}
   if(files.Count==0)throw new IOException("No saved Phoenix boot entry was found on the stick or on this PC. Nothing was changed.");
   foreach(var pair in files){progress("Writing "+pair.Key);Write(Path.Combine(root,"phoenix",pair.Key),pair.Value);}
   KeepOnStick(root,files);
   return "The stick starts Phoenix again (from "+source+").";
  }

  public static void KeepOnStick(string root,Dictionary<string,string> files){
   string folder=Path.Combine(root,"phoenix",StickBackup);Directory.CreateDirectory(folder);
   foreach(var pair in files)Write(Path.Combine(folder,pair.Key),pair.Value);
  }

  // A fresh stick: the verified payload (so it can also start recovery), then the Phoenix entry.
  public static string CreateStick(UsbDisk disk,string bundle,bool format,Dictionary<string,string> files,CancellationToken token,Action<string> progress){
   if(files==null||files.Count==0)throw new IOException("No saved Phoenix boot entry was found on this PC. Install with this version of Setup first, or copy the files into "+Path.Combine(PcFolder,"latest")+".");
   Usb.Prepare(disk,bundle,format,token,progress);
   var now=Usb.List(token).Find(d=>d.Number==disk.Number&&d.UniqueId==disk.UniqueId&&!String.IsNullOrEmpty(d.Drive));
   if(now==null)throw new IOException("The USB stick could not be found again after copying. Nothing else was changed.");
   string root=now.Drive+":\\";
   foreach(var pair in files){progress("Writing "+pair.Key);Write(Path.Combine(root,"phoenix",pair.Key),pair.Value);}
   KeepOnStick(root,files);
   return "The new stick is ready. Put it in the DVR's rear USB port and switch the DVR on.";
  }
 }
}
