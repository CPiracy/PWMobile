import com.google.protobuf.DescriptorProtos.FileDescriptorSet;
import com.google.protobuf.Descriptors.Descriptor;
import com.google.protobuf.Descriptors.FileDescriptor;
import com.google.protobuf.DynamicMessage;
import com.google.protobuf.TextFormat;
import java.io.BufferedReader;
import java.io.BufferedWriter;
import java.io.InputStreamReader;
import java.io.OutputStreamWriter;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.HexFormat;

/** Check Python binary inputs against separately constructed Java models. */
public final class Interop {
  private static final HexFormat HEX = HexFormat.of();

  private Interop() {}

  /** Create a second writer that emits packed repeated scalars for the compatibility cases. */
  private static FileDescriptor packedWriter(FileDescriptor schema) throws Exception {
    var copy = schema.toProto().toBuilder();
    for (Descriptor message : schema.getMessageTypes()) {
      var writer = copy.getMessageTypeBuilder(message.getIndex());
      for (var field : message.getFields()) {
        if (field.isPackable()) {
          writer.getFieldBuilder(field.getIndex()).getOptionsBuilder().setPacked(true);
        }
      }
    }
    return FileDescriptor.buildFrom(copy.build(), new FileDescriptor[0]);
  }

  /** Construct the expected value from text without consulting the binary input. */
  private static DynamicMessage build(Descriptor type, String text) throws Exception {
    var builder = DynamicMessage.newBuilder(type);
    TextFormat.getParser().merge(text, builder);
    return builder.build();
  }

  /** Stream indexed rows for the reverse check, preserving empty messages and explicit zeroes. */
  public static void main(String[] args) throws Exception {
    var files = FileDescriptorSet.parseFrom(Files.readAllBytes(Path.of(args[0])));
    if (files.getFileCount() != 1) {
      throw new IllegalArgumentException("Expected a single numeric schema");
    }
    var schema = FileDescriptor.buildFrom(files.getFile(0), new FileDescriptor[0]);
    var packed = packedWriter(schema);
    var input = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.US_ASCII));
    var output = new BufferedWriter(new OutputStreamWriter(System.out, StandardCharsets.US_ASCII));
    for (String line; (line = input.readLine()) != null; ) {
      String[] parts = line.split("\t", -1);
      String name = parts[1];
      var type = schema.findMessageTypeByName(name);
      var expected = build(type, parts[4]);
      var received = DynamicMessage.parseFrom(type, HEX.parseHex(parts[3]));
      if (!received.equals(expected)) {
        throw new IllegalStateException("Different Java value at " + parts[0] + " " + name);
      }
      var reply = switch (parts[2]) {
        case "regular" -> expected;
        case "packed" -> build(packed.findMessageTypeByName(name), parts[4]);
        default -> throw new IllegalArgumentException("Unknown encoding");
      };
      output.write(String.join("\t", parts[0], name, parts[2], HEX.formatHex(reply.toByteArray())));
      output.newLine();
    }
    output.flush();
  }
}
