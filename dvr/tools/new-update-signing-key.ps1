param([Parameter(Mandatory=$true)][string]$PrivateKey,[Parameter(Mandatory=$true)][string]$PublicKey)
$ErrorActionPreference='Stop'
if ((Test-Path -LiteralPath $PrivateKey) -or (Test-Path -LiteralPath $PublicKey)) { throw 'Refusing to replace an existing signing key' }
$rsa=[System.Security.Cryptography.RSA]::Create()
try {
 $rsa.KeySize=3072
 $key=$rsa.ExportParameters($true)
 $public=@{n=[Convert]::ToBase64String($key.Modulus);e=[Convert]::ToBase64String($key.Exponent)}
 $private=@{n=$public.n;e=$public.e;d=[Convert]::ToBase64String($key.D)}
 $utf8=New-Object System.Text.UTF8Encoding($false)
 [IO.File]::WriteAllText($PrivateKey,(ConvertTo-Json $private -Compress)+"`n",$utf8)
 if ($env:OS -eq 'Windows_NT') {
  $acl=New-Object System.Security.AccessControl.FileSecurity
  $acl.SetAccessRuleProtection($true,$false)
  $acl.SetOwner([Security.Principal.WindowsIdentity]::GetCurrent().User)
  $rule=New-Object System.Security.AccessControl.FileSystemAccessRule([Security.Principal.WindowsIdentity]::GetCurrent().User,'FullControl','Allow')
  $acl.AddAccessRule($rule)
  Set-Acl -LiteralPath $PrivateKey -AclObject $acl
 } else { & chmod 600 -- $PrivateKey; if ($LASTEXITCODE -ne 0) { throw 'Cannot protect the private key' } }
 [IO.File]::WriteAllText($PublicKey,(ConvertTo-Json $public -Compress)+"`n",$utf8)
 Write-Output 'Generated a publisher key pair. Keep the private key outside source and release archives.'
} finally { $rsa.Dispose() }
