from setuptools import setup, find_packages

setup(
    name="ariadne_trace",                     
    version="1.0.0",
    packages=find_packages(include=["ariadne_trace", "ariadne_trace.*"]),
    include_package_data=True,               
    install_requires=[
        "numpy",
        "matplotlib",
        "bcc",
        "pyyaml",
    ],
    scripts=[
        "scripts/csv_to_flamegraph_json.py",
        "scripts/insert_cupti_events.py",
        "scripts/insert_full_trace_chain.py",
    ],
    description="Cross-layer AI/ML tracing framework (Python/eBPF/CUPTI/GPU) inspired by Ariadne's thread",
    author="FANG JIAWEN, GE CHANG, LIN LU",
    author_email="fangjw6@mail2.sysu.edu.cn",
    url="https://your.project.repo",        # 可选
    classifiers=[
        "Programming Language :: Python :: 3.10",
        "License :: OSI Approved :: MIT License",
        "Operating System :: OS Independent",
    ],
)
