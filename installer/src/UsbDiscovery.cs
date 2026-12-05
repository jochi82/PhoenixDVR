using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Management;
using System.Threading;

namespace PhoenixSetup {
 // Copy scalar properties while the WMI objects are alive. Do not retain association objects.
 internal delegate List<Dictionary<string,object>> UsbQuery(string scope,string query,TimeSpan timeout,CancellationToken token);
 internal static class UsbDiscovery {
  internal const string Storage=@"root\Microsoft\Windows\Storage",Legacy=@"root\cimv2";
  internal static List<Dictionary<string,object>> Query(string scope,string query,TimeSpan timeout,CancellationToken token){
   var rows=new List<Dictionary<string,object>>();
   var options=new EnumerationOptions{Timeout=timeout,ReturnImmediately=true};
   using(var search=new ManagementObjectSearcher(new ManagementScope(scope),new ObjectQuery(query),options))
   using(var collection=search.Get()){
    foreach(ManagementObject item in collection){
     using(item){token.ThrowIfCancellationRequested();var row=new Dictionary<string,object>();foreach(PropertyData property in item.Properties)row[property.Name]=property.Value;rows.Add(row);}
    }
   }
   return rows;
  }
  static object Value(Dictionary<string,object> row,string name){object value;if(!row.TryGetValue(name,out value)||value==null)throw new InvalidDataException("Missing USB property: "+name);return value;}
  static long Number(Dictionary<string,object> row,string name){return Convert.ToInt64(Value(row,name));}
  static bool Flag(Dictionary<string,object> row,string name){return Convert.ToBoolean(Value(row,name));}
  static string Text(Dictionary<string,object> row,string name){object value;return row.TryGetValue(name,out value)?Convert.ToString(value):"";}
  internal static string Letter(object value){
   if(value==null)return "";
   string text=value is string?(string)value:Convert.ToChar(value).ToString();
   return text.Length==1&&text[0]>='D'&&text[0]<='Z'?text:"";
  }
  static string Style(long value){switch(value){case 0:return "RAW";case 1:return "MBR";case 2:return "GPT";default:throw new InvalidDataException("Unknown USB partition style");}}
  internal static List<UsbDisk> List(UsbQuery query,CancellationToken token,Action<string> warning=null,TimeSpan? budget=null){
   var clock=Stopwatch.StartNew();var limit=budget??TimeSpan.FromSeconds(30);
   Func<string,string,List<Dictionary<string,object>>> read=(scope,sql)=>{
    token.ThrowIfCancellationRequested();TimeSpan remaining=limit-clock.Elapsed;if(remaining<=TimeSpan.Zero)throw new TimeoutException("USB discovery exceeded its 30-second query budget");
    try{
     var rows=query(scope,sql,remaining,token);token.ThrowIfCancellationRequested();
     if(clock.Elapsed>=limit)throw new TimeoutException("USB discovery exceeded its 30-second query budget");return rows;
    }catch(OperationCanceledException){throw;}catch(TimeoutException){throw;}catch(Exception error){throw new IOException("USB discovery query failed ("+scope+"; "+sql+"): "+error.Message,error);}
   };
   var disks=read(Storage,"SELECT Number,FriendlyName,Size,BusType,PartitionStyle,IsBoot,IsSystem,IsOffline,IsReadOnly FROM MSFT_Disk WHERE BusType=7");
   var found=new List<UsbDisk>();if(disks.Count==0)return found;
   List<Dictionary<string,object>> volumes;
   try{volumes=read(Storage,"SELECT DriveLetter,FileSystem FROM MSFT_Volume");}
   catch(IOException error){volumes=new List<Dictionary<string,object>>();if(warning!=null)warning("Volume details unavailable; USB file systems will be shown as unknown. "+error);}
   foreach(var disk in disks){
    token.ThrowIfCancellationRequested();string label=Text(disk,"Number");
    try{
     int number=checked((int)Number(disk,"Number"));long size=Number(disk,"Size");
     if(number<0||Number(disk,"BusType")!=7||size<=0||size>UsbDisk.MaximumSize||Flag(disk,"IsBoot")||Flag(disk,"IsSystem")||Flag(disk,"IsOffline")||Flag(disk,"IsReadOnly"))continue;
     if(disks.FindAll(d=>Text(d,"Number")==label).Count!=1)throw new InvalidDataException("Ambiguous Storage disk number");
     string style=Style(Number(disk,"PartitionStyle"));
     // Keep the PNP identity and legacy size expected by Assert-UsbIdentity in the formatter.
     // A disagreeing number is never remapped to a different physical device.
     var legacy=read(Legacy,"SELECT Index,PNPDeviceID,Size,InterfaceType FROM Win32_DiskDrive WHERE Index="+number);
     if(legacy.Count!=1||Number(legacy[0],"Index")!=number||Text(legacy[0],"InterfaceType")!="USB"||String.IsNullOrWhiteSpace(Text(legacy[0],"PNPDeviceID")))throw new InvalidDataException("Legacy USB identity does not match the Storage disk number");
     long legacySize=Number(legacy[0],"Size");if(legacySize<=0||legacySize>UsbDisk.MaximumSize)continue;
     var parts=read(Storage,"SELECT DiskNumber,PartitionNumber,DriveLetter,IsBoot,IsSystem FROM MSFT_Partition WHERE DiskNumber="+number);
     bool protect=false;var partNumbers=new HashSet<long>();
     foreach(var part in parts){
      if(Number(part,"DiskNumber")!=number||Number(part,"PartitionNumber")<=0||!partNumbers.Add(Number(part,"PartitionNumber")))throw new InvalidDataException("Partition identity does not match the USB disk");
      if(Flag(part,"IsBoot")||Flag(part,"IsSystem"))protect=true;
     }
     if(protect)continue;
     bool mounted=false;
     foreach(var part in parts){
      object rawLetter;part.TryGetValue("DriveLetter",out rawLetter);string drive=Letter(rawLetter);if(drive=="")continue;
      var matching=volumes.FindAll(v=>{object raw;v.TryGetValue("DriveLetter",out raw);return Letter(raw)==drive;});
      string fileSystem=matching.Count==1?Text(matching[0],"FileSystem"):"";
      found.Add(new UsbDisk{Number=number,UniqueId=Text(legacy[0],"PNPDeviceID"),FriendlyName=Text(disk,"FriendlyName"),Size=legacySize,Drive=drive,FileSystem=fileSystem,PartitionStyle=style,PartitionNumber=checked((int)Number(part,"PartitionNumber")),BusType="USB"});mounted=true;
     }
     // Initialized but unlettered media must remain selectable for explicit formatting.
     if(!mounted)found.Add(new UsbDisk{Number=number,UniqueId=Text(legacy[0],"PNPDeviceID"),FriendlyName=Text(disk,"FriendlyName"),Size=legacySize,Drive="",FileSystem="",PartitionStyle=style,PartitionNumber=0,BusType="USB"});
    }catch(OperationCanceledException){throw;}catch(TimeoutException){throw;}catch(Exception error){if(warning!=null)warning("Skipped USB disk "+label+": "+error);}
   }
   return found;
  }
 }
}
