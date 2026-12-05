using System;
using System.Collections.Generic;
using System.Drawing;
using System.Net;
using System.Windows.Forms;

namespace PhoenixSetup {
 // Ethernet and Wi-Fi addresses for the DVR, the same choices as Settings > Network
 // configuration on the TV. The result is the DVR's network.json format; the DVR checks it
 // again with the same rules (phoenix-network) before saving it.
 public static class NetworkCheck {
  public static uint? Parse(string text){
   text=(text??"").Trim();var parts=text.Split('.');if(parts.Length!=4)return null;uint value=0;
   foreach(string p in parts){int n;if(p.Length==0||p.Length>3||!int.TryParse(p,out n)||n<0||n>255||p!=n.ToString())return null;value=(value<<8)|(uint)n;}
   return value;
  }
  static int Prefix(uint mask){int bits=0;while(bits<32&&(mask&(0x80000000u>>bits))!=0)bits++;return (bits==32?mask==0xffffffffu:(mask<<bits)==0)?bits:-1;}
  // null when fine, else a message for the person.
  public static string Check(string label,bool isStatic,string address,string netmask,string gateway,string dns1,string dns2){
   foreach(string dns in new[]{dns1,dns2}){
    if(String.IsNullOrWhiteSpace(dns))continue;var d=Parse(dns);
    if(d==null)return label+": DNS server "+dns.Trim()+" must be four numbers from 0 to 255, like 1.1.1.1.";
    if(d==0||d>>24==127||d>>28==14||d==0xffffffffu)return label+": DNS server "+dns.Trim()+" can't be used.";
   }
   if(!isStatic)return null;
   var a=Parse(address);if(a==null)return label+": type the IP address as four numbers from 0 to 255, like 192.168.1.20.";
   var m=Parse(netmask);if(m==null)return label+": type the subnet mask, like 255.255.255.0.";
   int prefix=Prefix(m.Value);if(prefix<8||prefix>30)return label+": the subnet mask must be between 255.0.0.0 and 255.255.255.252.";
   uint net=a.Value&m.Value,broadcast=net|~m.Value;
   if(a==net||a==broadcast||a>>24==127||a>>24==0||a>>28==14||a>>16==0xa9fe)return label+": the IP address "+address.Trim()+" can't be used on this network.";
   var g=Parse(gateway);if(g==null)return label+": type the gateway (usually your router), like 192.168.1.1.";
   if((g.Value&m.Value)!=net||g==a||g==net||g==broadcast)return label+": the gateway must be another address on the same network as "+address.Trim()+".";
   return null;
  }
 }

 public sealed class AddressBox:GroupBox {
  readonly ComboBox mode=new ComboBox{DropDownStyle=ComboBoxStyle.DropDownList,Width=260};
  readonly TextBox address=new TextBox{Width=160},netmask=new TextBox{Width=160,Text="255.255.255.0"},gateway=new TextBox{Width=160},dns1=new TextBox{Width=160},dns2=new TextBox{Width=160};
  readonly List<Control> staticRows=new List<Control>();
  public readonly string Label;
  public AddressBox(string label){
   Label=label;Text=label;AutoSize=true;Padding=new Padding(10);ForeColor=Theme.Fg;
   var grid=new TableLayoutPanel{ColumnCount=2,AutoSize=true,Dock=DockStyle.Fill};Controls.Add(grid);
   mode.Items.AddRange(new object[]{"Automatic (DHCP)","Manual (static address)"});mode.SelectedIndex=0;
   Row(grid,"Addressing",mode,false);Row(grid,"IP address",address,true);Row(grid,"Subnet mask",netmask,true);Row(grid,"Gateway",gateway,true);
   Row(grid,"DNS server 1",dns1,false);Row(grid,"DNS server 2",dns2,false);
   var hint=new System.Windows.Forms.Label{Text="Leave the DNS servers empty to use your router's (or the gateway, for a manual address).",AutoSize=true,MaximumSize=new Size(480,0),ForeColor=Theme.Muted};
   grid.Controls.Add(hint,0,grid.RowCount++);grid.SetColumnSpan(hint,2);
   mode.SelectedIndexChanged+=(s,e)=>ShowRows();ShowRows();
  }
  void Row(TableLayoutPanel grid,string name,Control c,bool onlyStatic){
   int row=grid.RowCount++;var l=new System.Windows.Forms.Label{Text=name,AutoSize=true,Margin=new Padding(0,7,8,5)};grid.Controls.Add(l,0,row);grid.Controls.Add(c,1,row);
   if(onlyStatic){staticRows.Add(l);staticRows.Add(c);}
  }
  public bool IsStatic{get{return mode.SelectedIndex==1;}}
  void ShowRows(){foreach(var c in staticRows)c.Visible=IsStatic;}
  public string Problem(){return NetworkCheck.Check(Label,IsStatic,address.Text,netmask.Text,gateway.Text,dns1.Text,dns2.Text);}
  public bool Changed{get{return IsStatic||dns1.Text.Trim().Length>0||dns2.Text.Trim().Length>0;}}
  public Dictionary<string,object> Value(){
   var dns=new List<string>();foreach(var t in new[]{dns1,dns2})if(t.Text.Trim().Length>0)dns.Add(t.Text.Trim());
   var v=new Dictionary<string,object>{{"mode",IsStatic?"static":"dhcp"},{"dns",dns}};
   if(IsStatic){v["address"]=address.Text.Trim();v["netmask"]=netmask.Text.Trim();v["gateway"]=gateway.Text.Trim();}
   return v;
  }
  public string Summary(){
   if(!Changed)return Label+": automatic (DHCP)";
   var v=Value();return Label+": "+(IsStatic?address.Text.Trim()+", gateway "+gateway.Text.Trim():"automatic")+(((List<string>)v["dns"]).Count>0?", DNS "+String.Join(" ",((List<string>)v["dns"]).ToArray()):"");
  }
  public void Demo(){mode.SelectedIndex=1;address.Text="192.168.1.50";gateway.Text="192.168.1.1";dns1.Text="1.1.1.1";}
 }

 public sealed class NetworkDialog:Form {
  public readonly AddressBox Ethernet=new AddressBox("Ethernet"),Wifi=new AddressBox("Wi-Fi");
  bool wifiOn;
  // Wi-Fi addresses only when Wi-Fi is being set up (Control.Visible reads false while hidden).
  public bool WifiEnabled{get{return wifiOn;}set{wifiOn=value;Wifi.Visible=value;}}
  public NetworkDialog(bool wifi){
   Text="Network settings";StartPosition=FormStartPosition.CenterParent;Font=new Font("Segoe UI",10);MinimizeBox=false;MaximizeBox=false;BackColor=Theme.Bg;ForeColor=Theme.Fg;AutoSize=true;AutoSizeMode=AutoSizeMode.GrowAndShrink;
   var flow=new FlowLayoutPanel{FlowDirection=FlowDirection.TopDown,AutoSize=true,WrapContents=false,Padding=new Padding(18)};Controls.Add(flow);
   flow.Controls.Add(new System.Windows.Forms.Label{Text="Most homes need nothing here: the DVR gets its address from your router. Choose a manual address if you want the DVR to keep the same IP address. You can change these later on the TV in Settings > Network configuration.",AutoSize=true,MaximumSize=new Size(520,0),ForeColor=Theme.Muted,Margin=new Padding(3,0,3,10)});
   flow.Controls.Add(Ethernet);flow.Controls.Add(Wifi);WifiEnabled=wifi;
   var ok=new Button{Text="OK",AutoSize=true,Tag=Theme.Primary};var cancel=new Button{Text="Cancel",AutoSize=true,DialogResult=DialogResult.Cancel};
   ok.Click+=(s,e)=>{string problem=Ethernet.Problem()??(wifiOn?Wifi.Problem():null);
    if(problem==null&&Ethernet.IsStatic&&wifiOn&&Wifi.IsStatic&&Ethernet.Value()["address"].Equals(Wifi.Value()["address"]))problem="Ethernet and Wi-Fi need different IP addresses.";
    if(problem!=null){MessageBox.Show(this,problem,Text,MessageBoxButtons.OK,MessageBoxIcon.Information);return;}DialogResult=DialogResult.OK;Close();};
   flow.Controls.Add(Row(ok,cancel));AcceptButton=ok;CancelButton=cancel;
   Theme.Apply(this);
  }
  static FlowLayoutPanel Row(params Control[] c){var r=new FlowLayoutPanel{AutoSize=true};r.Controls.AddRange(c);return r;}
  // null: everything automatic (the DVR's default, nothing to send).
  public Dictionary<string,object> Result(){
   if(!Ethernet.Changed&&!(wifiOn&&Wifi.Changed))return null;
   var v=new Dictionary<string,object>{{"ethernet",Ethernet.Value()}};if(wifiOn)v["wifi"]=Wifi.Value();return v;
  }
  public string Summary(){return Ethernet.Summary()+(wifiOn?"\n"+Wifi.Summary():"");}
 }
}
