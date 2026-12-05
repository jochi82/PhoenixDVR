using System;
using System.Collections.Generic;
using System.IO;
using System.Threading;

namespace PhoenixSetup {
 internal static class UsbDiscoveryTests {
  static Dictionary<string,object> Row(params object[] fields){var row=new Dictionary<string,object>();for(int i=0;i<fields.Length;i+=2)row.Add((string)fields[i],fields[i+1]);return row;}
  sealed class Fixture {
   public List<Dictionary<string,object>> Disks=new List<Dictionary<string,object>>(),Volumes=new List<Dictionary<string,object>>();
   public Dictionary<int,List<Dictionary<string,object>>> Legacy=new Dictionary<int,List<Dictionary<string,object>>>(),Parts=new Dictionary<int,List<Dictionary<string,object>>>();
   public List<string> Warnings=new List<string>();public int Calls;public bool VolumeFailure;public int BadDisk=-1;public CancellationTokenSource Cancel;
   public Fixture(){Add(3);}
   public void Add(int number){
    Disks.Add(Row("Number",number,"FriendlyName","Test USB","Size",16L*1024*1024*1024,"BusType",7,"PartitionStyle",1,"IsBoot",false,"IsSystem",false,"IsOffline",false,"IsReadOnly",false));
    Legacy[number]=new List<Dictionary<string,object>>{Row("Index",number,"PNPDeviceID","test-usb-"+number,"Size",16L*1024*1024*1024,"InterfaceType","USB")};
    Parts[number]=new List<Dictionary<string,object>>{Row("DiskNumber",number,"PartitionNumber",1,"DriveLetter",'J',"IsBoot",false,"IsSystem",false)};
    Volumes.Add(Row("DriveLetter",'J',"FileSystem","FAT32"));
   }
   public List<Dictionary<string,object>> Query(string scope,string sql,TimeSpan timeout,CancellationToken token){
    Calls++;if(timeout<=TimeSpan.Zero||timeout>TimeSpan.FromSeconds(30))throw new Exception("Invalid provider timeout");
    if(Cancel!=null)Cancel.Cancel();token.ThrowIfCancellationRequested();
    if(sql.Contains("FROM MSFT_Disk"))return Disks;
    if(sql.Contains("FROM MSFT_Volume")){if(VolumeFailure)throw new InvalidOperationException("synthetic volume failure");return Volumes;}
    int number=Int32.Parse(sql.Substring(sql.LastIndexOf('=')+1));
    if(number==BadDisk)throw new InvalidOperationException("synthetic disk failure");
    if(scope==UsbDiscovery.Legacy)return Legacy[number];
    if(scope!=UsbDiscovery.Storage)throw new Exception("Unexpected namespace");
    return Parts[number];
   }
   public List<UsbDisk> Run(CancellationToken token=default(CancellationToken)){return UsbDiscovery.List(Query,token,Warnings.Add);}
  }
  public static void Run(Action<string,Action> test,Action<bool> assert){
   test("Storage discovery keeps mounted FAT32 identity and native partition number",()=>{
    var f=new Fixture();f.Parts[3][0]["PartitionNumber"]=2;var disks=f.Run();
    assert(disks.Count==1&&disks[0].Number==3&&disks[0].UniqueId=="test-usb-3"&&disks[0].Drive=="J"&&disks[0].FileSystem=="FAT32"&&disks[0].PartitionStyle=="MBR"&&disks[0].PartitionNumber==2);
   });
   test("Storage discovery returns an empty list without USB disks",()=>{var f=new Fixture();f.Disks.Clear();assert(f.Run().Count==0&&f.Calls==1);});
   test("RAW and initialized unlettered USB disks remain selectable for formatting",()=>{
    foreach(int style in new[]{0,1,2})foreach(bool partition in new[]{false,true}){
     var f=new Fixture();f.Disks[0]["PartitionStyle"]=style;if(partition)f.Parts[3][0]["DriveLetter"]=null;else f.Parts[3].Clear();
     var result=f.Run();assert(result.Count==1&&result[0].Drive==""&&result[0].PartitionStyle==(style==0?"RAW":style==1?"MBR":"GPT"));result[0].Guard(true);
     try{result[0].Guard(false);throw new Exception("Unlettered disk accepted without formatting");}catch(IOException){}
    }
   });
   test("Boot system offline and read-only Storage disks are excluded",()=>{
    foreach(string flag in new[]{"IsBoot","IsSystem","IsOffline","IsReadOnly"}){var f=new Fixture();f.Disks[0][flag]=true;assert(f.Run().Count==0);}
    foreach(string flag in new[]{"IsBoot","IsSystem"}){var f=new Fixture();f.Parts[3][0][flag]=true;assert(f.Run().Count==0);}
   });
   test("Storage and legacy capacity and USB guards both remain enforced",()=>{
    foreach(long size in new[]{0L,UsbDisk.MaximumSize+1}){var f=new Fixture();f.Disks[0]["Size"]=size;assert(f.Run().Count==0);f=new Fixture();f.Legacy[3][0]["Size"]=size;assert(f.Run().Count==0);}
    var max=new Fixture();max.Disks[0]["Size"]=UsbDisk.MaximumSize;max.Legacy[3][0]["Size"]=UsbDisk.MaximumSize;assert(max.Run().Count==1);
    var other=new Fixture();other.Disks[0]["BusType"]=11;assert(other.Run().Count==0);other=new Fixture();other.Legacy[3][0]["InterfaceType"]="SCSI";assert(other.Run().Count==0);
   });
   test("Disagreeing missing or ambiguous legacy identity is never remapped",()=>{
    var f=new Fixture();f.Legacy[3][0]["Index"]=4;assert(f.Run().Count==0&&f.Warnings.Count==1);
    f=new Fixture();f.Legacy[3][0]["PNPDeviceID"]="";assert(f.Run().Count==0);
    f=new Fixture();f.Legacy[3].Clear();assert(f.Run().Count==0);
    f=new Fixture();f.Legacy[3].Add(f.Legacy[3][0]);assert(f.Run().Count==0);
   });
   test("Legacy capacity snapshot is retained for formatter identity rechecks",()=>{
    var f=new Fixture();f.Legacy[3][0]["Size"]=16L*1024*1024*1024-512;assert(f.Run()[0].Size==(long)f.Legacy[3][0]["Size"]);
   });
   test("Mismatched or duplicate partition identities exclude the disk",()=>{
    var f=new Fixture();f.Parts[3][0]["DiskNumber"]=4;assert(f.Run().Count==0&&f.Warnings.Count==1);
    f=new Fixture();f.Parts[3].Add(f.Parts[3][0]);assert(f.Run().Count==0);
    f=new Fixture();f.Disks.Add(f.Disks[0]);assert(f.Run().Count==0);
   });
   test("A failed USB query does not hide another healthy USB disk",()=>{
    var f=new Fixture();f.Add(4);f.BadDisk=3;var result=f.Run();assert(result.Count==1&&result[0].Number==4&&f.Warnings.Count==1&&f.Warnings[0].Contains("synthetic disk failure")&&f.Warnings[0].Contains("InvalidOperationException"));
   });
   test("Unavailable volume details retain the disk with an unknown file system",()=>{
    var f=new Fixture();f.VolumeFailure=true;var result=f.Run();assert(result.Count==1&&result[0].Drive=="J"&&result[0].FileSystem==""&&f.Warnings.Count==1&&f.Warnings[0].Contains("synthetic volume failure"));
    f=new Fixture();f.Volumes.Clear();assert(f.Run().Count==1&&f.Run()[0].FileSystem=="");
   });
   test("Provider Char16 drive letters are normalized without accepting system letters",()=>{
    assert(UsbDiscovery.Letter('J')=="J"&&UsbDiscovery.Letter((ushort)74)=="J"&&UsbDiscovery.Letter("J")=="J"&&UsbDiscovery.Letter(null)==""&&UsbDiscovery.Letter((ushort)0)==""&&UsbDiscovery.Letter('C')==""&&UsbDiscovery.Letter("JJ")=="");
   });
   test("Discovery cancellation is propagated without being treated as a failed disk",()=>{
    using(var cancel=new CancellationTokenSource()){
     var f=new Fixture();f.Cancel=cancel;try{f.Run(cancel.Token);throw new Exception("Cancellation ignored");}catch(OperationCanceledException){}assert(f.Warnings.Count==0);
    }
   });
   test("An exhausted discovery budget never queries the provider",()=>{
    var f=new Fixture();try{UsbDiscovery.List(f.Query,CancellationToken.None,f.Warnings.Add,TimeSpan.Zero);throw new Exception("Timeout ignored");}catch(TimeoutException){}assert(f.Calls==0);
   });
   test("Missing safety flags and unknown partition styles fail closed",()=>{
    var f=new Fixture();f.Disks[0].Remove("IsSystem");assert(f.Run().Count==0&&f.Warnings.Count==1);
    f=new Fixture();f.Disks[0]["PartitionStyle"]=99;assert(f.Run().Count==0&&f.Warnings.Count==1);
   });
  }
 }
}
