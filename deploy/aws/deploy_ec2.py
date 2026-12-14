"""Despliega Aceros AZA (app Flask completa) en una instancia EC2 de AWS Academy.

Uso:
    set AWS_ACCESS_KEY_ID=...
    set AWS_SECRET_ACCESS_KEY=...
    set AWS_SESSION_TOKEN=...
    python deploy/aws/deploy_ec2.py

También acepta las credenciales en deploy/aws/aws.env con esas tres claves.
La instancia corre Docker y publica la app en el puerto 80.
"""
from __future__ import annotations

import base64
import json
import os
import secrets
import string
import time
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]

REGION = os.getenv("AWS_REGION", "us-east-1")
REPO = os.getenv("AZA_REPO", "https://github.com/Carva1022/aceros_aza.git")
BRANCH = os.getenv("AZA_BRANCH", "main")
KEY_NAME = os.getenv("AZA_KEY_NAME", f"aceros-aza-key-{int(time.time())}")
SG_NAME = os.getenv("AZA_SG_NAME", "aceros-aza-sg")
TAG = "aceros-aza-demo"


def load_env_file() -> None:
    path = HERE / "aws.env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


def password(size: int = 20) -> str:
    alphabet = string.ascii_letters + string.digits + "-_"
    return "".join(secrets.choice(alphabet) for _ in range(size))


def get_session():
    return boto3.session.Session(region_name=REGION)


def default_vpc(ec2):
    vpcs = ec2.describe_vpcs(Filters=[{"Name": "isDefault", "Values": ["true"]}])["Vpcs"]
    if not vpcs:
        vpcs = ec2.describe_vpcs()["Vpcs"]
    if not vpcs:
        raise SystemExit("La cuenta no tiene VPC. Crea una en la consola de AWS Academy.")
    vpc_id = vpcs[0]["VpcId"]
    subnets = ec2.describe_subnets(Filters=[{"Name": "vpc-id", "Values": [vpc_id]}])["Subnets"]
    if not subnets:
        raise SystemExit("La VPC no tiene subredes disponibles.")
    return vpc_id, subnets[0]["SubnetId"]


def ubuntu_ami(session) -> str:
    try:
        ssm = session.client("ssm")
        name = (
            "/aws/service/canonical/ubuntu/server/22.04/stable/current/"
            "amd64/hvm/ebs-gp2/ami-id"
        )
        return ssm.get_parameter(Name=name)["Parameter"]["Value"]
    except Exception:
        ec2 = session.client("ec2")
        images = ec2.describe_images(
            Owners=["099720109477"],
            Filters=[
                {"Name": "name", "Values": ["ubuntu/images/hvm-ssd/ubuntu-jammy-22.04-amd64-server-*"]},
                {"Name": "state", "Values": ["available"]},
            ],
        )["Images"]
        if not images:
            raise SystemExit("No se encontró una AMI de Ubuntu 22.04.")
        return sorted(images, key=lambda item: item["CreationDate"])[-1]["ImageId"]


def ensure_key_pair(ec2) -> Path:
    pem = HERE / f"{KEY_NAME}.pem"
    try:
        created = ec2.create_key_pair(KeyName=KEY_NAME)
        pem.write_text(created["KeyMaterial"], encoding="utf-8")
        print(f"Key pair creado: {pem}")
    except ClientError as error:
        if "already exists" not in str(error) and "InvalidKeyPair.Duplicate" not in str(error):
            raise
        print(f"Key pair existente: {KEY_NAME} (sin .pem local)")
    return pem


def ensure_security_group(ec2, vpc_id: str) -> str:
    try:
        group = ec2.create_security_group(
            GroupName=SG_NAME, Description="Aceros AZA demo web", VpcId=vpc_id
        )
        group_id = group["GroupId"]
    except ClientError as error:
        if "already exists" not in str(error) and "InvalidGroup.Duplicate" not in str(error):
            raise
        groups = ec2.describe_security_groups(GroupNames=[SG_NAME])["SecurityGroups"]
        group_id = groups[0]["GroupId"]
    try:
        ec2.authorize_security_group_ingress(
            GroupId=group_id,
            IpPermissions=[
                {"IpProtocol": "tcp", "FromPort": 80, "ToPort": 80,
                 "IpRanges": [{"CidrIp": "0.0.0.0/0"}]},
                {"IpProtocol": "tcp", "FromPort": 22, "ToPort": 22,
                 "IpRanges": [{"CidrIp": "0.0.0.0/0"}]},
            ],
        )
    except ClientError as error:
        if "already exists" not in str(error) and "InvalidPermission.Duplicate" not in str(error):
            raise
    return group_id


def launch(ec2, ami: str, subnet_id: str, group_id: str, user_data: str):
    encoded = base64.b64encode(user_data.encode("utf-8")).decode("ascii")
    for instance_type in (os.getenv("AZA_INSTANCE_TYPE", "t3.micro"), "t2.micro"):
        try:
            response = ec2.run_instances(
                ImageId=ami,
                InstanceType=instance_type,
                MinCount=1,
                MaxCount=1,
                KeyName=KEY_NAME,
                SecurityGroupIds=[group_id],
                SubnetId=subnet_id,
                UserData=encoded,
                TagSpecifications=[
                    {"ResourceType": "instance",
                     "Tags": [{"Key": "Name", "Value": TAG}]},
                ],
            )
            instance_id = response["Instances"][0]["InstanceId"]
            print(f"Instancia {instance_id} lanzada como {instance_type}.")
            return instance_id
        except ClientError as error:
            code = error.response.get("Error", {}).get("Code", "")
            if code in {
                "InvalidParameterValue",
                "UnsupportedOperation",
                "UnauthorizedOperation",
                "InsufficientInstanceCapacity",
                "InvalidParameterCombination",
            }:
                print(f"{instance_type} no disponible ({code}), probando el siguiente...")
                continue
            raise
    raise SystemExit("No se pudo lanzar la instancia con los tipos probados.")


def public_ip(ec2, instance_id: str) -> str:
    waiter = ec2.get_waiter("instance_running")
    waiter.wait(InstanceIds=[instance_id], WaiterConfig={"Delay": 5, "MaxAttempts": 60})
    for _ in range(60):
        reservation = ec2.describe_instances(InstanceIds=[instance_id])["Reservations"][0]
        instance = reservation["Instances"][0]
        ip = instance.get("PublicIpAddress")
        if ip:
            return ip
        time.sleep(5)
    raise SystemExit("La instancia no obtuvo IP pública.")


def main() -> int:
    load_env_file()
    if not os.getenv("AWS_ACCESS_KEY_ID"):
        raise SystemExit("Faltan credenciales AWS (AWS_ACCESS_KEY_ID/AWS_SECRET_ACCESS_KEY/AWS_SESSION_TOKEN).")

    session = get_session()
    ec2 = session.client("ec2")

    print(f"Región: {REGION}")
    vpc_id, subnet_id = default_vpc(ec2)
    print(f"VPC: {vpc_id} · Subred: {subnet_id}")

    ami = ubuntu_ami(session)
    print(f"AMI: {ami}")

    ensure_key_pair(ec2)
    group_id = ensure_security_group(ec2, vpc_id)
    print(f"Security group: {group_id}")

    admin_pass = password()
    capture_key = password(32)
    template = (HERE / "user_data.sh").read_text(encoding="utf-8")
    user_data = (
        template
        .replace("__REPO__", REPO)
        .replace("__BRANCH__", BRANCH)
        .replace("__SECRET__", password(48))
        .replace("__ADMIN_PASS__", admin_pass)
        .replace("__CAPTURE_KEY__", capture_key)
    )

    instance_id = launch(ec2, ami, subnet_id, group_id, user_data)
    ip = public_ip(ec2, instance_id)
    url = f"http://{ip}/"

    record = {
        "region": REGION,
        "instance_id": instance_id,
        "public_ip": ip,
        "url": url,
        "admin_user": "admin",
        "admin_password": admin_pass,
        "capture_api_key": capture_key,
    }
    (HERE / "instance.json").write_text(json.dumps(record, indent=2), encoding="utf-8")

    print("\nListo. La app tarda 3-5 minutos en instalar Docker y compilar.")
    print(f"URL: {url}")
    print(f"Usuario: admin")
    print(f"Contraseña: {admin_pass}")
    print(f"Datos guardados en {HERE / 'instance.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
